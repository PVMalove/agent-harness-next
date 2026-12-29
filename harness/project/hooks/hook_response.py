#!/usr/bin/env python3
"""Конверт ответа управляемых hooks: JSON-вердикт, код возврата и профиль политики (issue #794).

Каждый управляемый hook событий перезапускается через этот модуль: ``hook_response.py run
<hook_id> <команда...>`` читает stdin, запускает исходный сценарий с тем же stdin и печатает вердикт
``{hook_id, profile, decision, reason_code, fmea, remedy, evidence_ref}`` последней строкой stderr.
Код возврата: 0 для allow/warn, 2 для block. JSON не пишется в stdout: Claude Code разбирает stdout
при коде 0 как собственный протокол, а значения ``allow``/``warn`` в нём не определены.

Профиль берётся только из ключа ``hook_policy`` файла ``.harness/project.json`` проекта, где лежит
этот модуль (``.claude/hooks/hook_response.py``). Переменные окружения, включая ``HOOK_PROFILE``, и
входные данные инструмента не читаются. Проект без ключа (и без файла) получает ``standard``; ключ,
который нельзя разобрать, или файл, который нельзя прочитать, даёт ``strict`` (только в строгую
сторону). Hook не знает роль и пути команды, поэтому не может проверить условия эскалации и применяет
самую строгую эскалацию ко всем вызовам: профиль становится не слабее базового и не слабее любой
эскалации (``hook_policy.resolve_profile`` для вызова с подходящими ролью и путями не выше этого).

Критичный hook при внутренней ошибке блокирует (код 2); зависание тела дольше ``INNER_TIMEOUT_SECONDS``
тоже внутренняя ошибка: процесс прерывается, критичный hook блокирует; поведенческий (``require-bounded-check``) и
учётные (``count-skill-usage``, ``mark-qa-gate-passed``) разрешают с предупреждением (код 0). Профиль
``minimal`` понижает блокировку поведенческого hook до предупреждения; критичные hooks блокируют в любом
профиле (ADR 0024). Advisory-hooks ChangeImpact (``ADVISORY_HOOKS``) не блокируют никогда: тело
предупреждает префиксом причины при коде 0, а в профиле вне ``ACTIVE_PROFILES`` тело не запускается.
Их внутренняя ошибка (префикс ``[internal-error]``, иной код, тайм-аут ``ADVISORY_TIMEOUT_SECONDS``
или свой из ``TIMEOUTS``) даёт warn с кодом 0 и пустым stdout. Advisory-hook ``runtime-autostart``
(ADR 0031) запускает и освобождает runtime во всех профилях.
Проанализированный режим отказа (ADR 0041) тело называет префиксом ``[<reason_code>] `` первой строки
stderr: тогда ``fmea`` — GUID записи каталога FMEA, а ``remedy`` — её ``recovery`` из генерируемого
соседнего модуля ``hook_fmea.py``. Прочие вердикты несут ``fmea: null`` и подсказку из stderr тела;
старая установка без ``hook_fmea.py`` тоже даёт ``fmea: null``, решение блокировки не меняется.
Только стандартная библиотека, Python 3.9+.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple

# Соседний генерируемый модуль: hook запускается как скрипт или грузится тестом по пути файла.
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)
# reason_code -> (GUID, title, recovery) проанализированных режимов отказа каталога FMEA.
HOOK_FMEA: Dict[str, Tuple[str, str, str]] = {}
_write_bytecode_flag = sys.dont_write_bytecode
sys.dont_write_bytecode = True
try:
    if TYPE_CHECKING:
        from harness.project.hooks import hook_drivers, hook_fmea
    else:
        # .claude/hooks must stay prunable by uninstall: never leave __pycache__ next to it.
        # The flag is restored so that later imports of the process keep their own setting.
        try:
            import hook_drivers
        except ImportError:  # установка или изолированный тест без hook_drivers.py
            hook_drivers = None  # type: ignore[assignment]
        try:
            import hook_fmea
        except (
            ImportError
        ):  # установка до hook_fmea.py: вердикт без fmea, решение то же
            hook_fmea = None  # type: ignore[assignment]
    if hook_fmea is not None:
        HOOK_FMEA = dict(hook_fmea.HOOK_FMEA)
finally:
    sys.dont_write_bytecode = _write_bytecode_flag


def _detect_runtime(event: object) -> str:
    if hook_drivers is not None:
        return hook_drivers.detect_runtime(event)
    fields = event if isinstance(event, dict) else {}
    if "turn_id" in fields or fields.get("tool_name") == "apply_patch":
        return "codex"
    if os.environ.get("CLAUDE_PROJECT_DIR"):
        return "claude"
    if "model" in fields:
        return "codex"
    return "unknown"


def _supports_ask(runtime: str) -> bool:
    if hook_drivers is not None:
        return hook_drivers.supports_ask(runtime)
    return runtime == "claude" and bool(os.environ.get("CLAUDE_PROJECT_DIR"))


def _normalize_payload(runtime: str, payload: bytes) -> Tuple[bytes, bool]:
    if hook_drivers is not None:
        return hook_drivers.normalize_payload(runtime, payload)
    return payload, True


def _render_output(
    runtime: str, stdout: bytes, stderr: bytes, response: Dict[str, object]
) -> Tuple[bytes, bytes, int]:
    if hook_drivers is not None:
        return hook_drivers.render_output(runtime, stdout, stderr, response)
    stdout_out = stdout
    if response["decision"] == "ask":
        stdout_out = json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": response["remedy"],
                }
            },
            ensure_ascii=False,
        ).encode("utf-8")
    line = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
    if stderr and not stderr.endswith(b"\n"):
        stderr += b"\n"
    decision = response["decision"]
    assert isinstance(decision, str)
    return stdout_out, stderr + line.encode("utf-8") + b"\n", EXIT_CODES[decision]


# hook_id -> (reason_code блокировки, критичность); ``ok`` — hook не блокирует по замыслу.
# Значения зарегистрированы в systemFields.v1 (hook.id, hook.reason_code);
# tests/orchestration/test_system_fields_contract.py сверяет их.
HOOKS: Dict[str, Tuple[str, bool]] = {
    "block-dangerous-git": ("dangerous-git", True),
    "block-direct-master": ("direct-commit", True),
    "block-pr-merge": ("pr-merge", True),
    "block-public-attribution": ("public-attribution", True),
    "check-branch-name": ("branch-name", True),
    "check-worktree-branch-name": ("worktree-branch-name", True),
    "block-scratch-outside-docs-tasks": ("scratch-location", True),
    "require-qa-gate": ("qa-gate-missing", True),
    "protect-hook-policy": ("hook-policy-protected", True),
    "require-bounded-check": ("unbounded-check", False),
    "count-skill-usage": ("ok", False),
    "mark-qa-gate-passed": ("ok", False),
    "impact-first-touch": ("risky-path-first-touch", False),
    "targeted-check-reminder": ("targeted-checks-unreported", False),
    "sensitive-path-recheck": ("sensitive-path-touched", False),
    "runtime-autostart": ("runtime-autostart-failed", False),
}
# Advisory-hooks ChangeImpact (ADR 0024, раздел 2a): тело всегда завершается кодом 0 и называет
# предупреждение префиксом ``[reason_code] `` строки stderr, следующая строка ``evidence_ref=<путь>``
# называет evidence; тело, которое проверяет несколько путей, печатает пару строк на каждый путь. Конверт никогда их не блокирует. Hook работает только в профилях
# ``ACTIVE_PROFILES``: в остальных конверт отвечает allow, не запуская тело.
ACTIVE_PROFILES: Dict[str, Tuple[str, ...]] = {
    "impact-first-touch": ("standard", "strict"),
    "targeted-check-reminder": ("standard", "strict"),
    "sensitive-path-recheck": ("strict",),
    # Автозапуск runtime (ADR 0031): во всех профилях, никогда не блокирует.
    "runtime-autostart": ("minimal", "standard", "strict"),
}
ADVISORY_HOOKS = tuple(ACTIVE_PROFILES)
EVIDENCE_PREFIX = "evidence_ref="
# Дополнительные причины блокировки: сценарий называет одну из них префиксом ``[reason_code] `` stderr.
EXTRA_REASONS: Dict[str, Tuple[str, ...]] = {
    "protect-hook-policy": (
        "hook-policy-changed",
        "hook-policy-unparseable",
        "project-json-shell-write",
        "agent-config-edit",
        "apply-patch-unparseable",
    ),
    "block-scratch-outside-docs-tasks": ("apply-patch-unparseable", "pr-body-location"),
    "block-public-attribution": ("public-metadata-file-unreadable",),
    "block-direct-master": ("direct-commit-unresolved",),
    "block-dangerous-git": ("branch-force-delete",),
    "require-bounded-check": ("hook-check-crashed",),
}
PROFILES = ("minimal", "standard", "strict")
DEFAULT_PROFILE = "standard"
STRICT_PROFILE = "strict"
DECISIONS = ("allow", "warn", "ask", "block")
REASON_OK = "ok"
REASON_INTERNAL_ERROR = "internal-error"
REASON_CODES = tuple(
    dict.fromkeys(
        [
            REASON_OK,
            REASON_INTERNAL_ERROR,
            *(reason for reason, _ in HOOKS.values()),
            *(reason for reasons in EXTRA_REASONS.values() for reason in reasons),
        ]
    )
)
REASON_PREFIX = re.compile(r"\[([a-z][a-z-]*)\] ")
ENVELOPE_FIELDS = (
    "hook_id",
    "profile",
    "decision",
    "reason_code",
    "fmea",
    "remedy",
    "evidence_ref",
)
EXIT_CODES = {"allow": 0, "warn": 0, "ask": 0, "block": 2}
# Отказы, которые человек снимает ручным подтверждением: сценарий завершается кодом 3 с префиксом
# ``[reason_code] ``. Вердикт ``ask`` выдаётся только там, где runtime понимает протокол stdout
# (Claude Code задаёт CLAUDE_PROJECT_DIR); иначе тот же отказ остаётся ``block``.
ASK_EXIT_CODE = 3
ASK_REASONS: Dict[str, Tuple[str, ...]] = {
    "protect-hook-policy": ("project-json-shell-write",),
}
# Маркер повторного запуска: исходный сценарий видит его и не оборачивает себя второй раз.
ENVELOPE_MARKER = "HARNESS_HOOK_ENVELOPE"
REMEDY_LIMIT = 1000
# Меньше тайм-аута hook-а в runtime (60 с): при зависании тела вердикт выдаёт конверт, а не runtime.
INNER_TIMEOUT_SECONDS = 50
# Тело advisory-hook стоит на горячем пути каждой правки: его тайм-аут короче.
ADVISORY_TIMEOUT_SECONDS = 10
# Advisory-hooks со своим тайм-аутом: ``runtime-autostart`` ждёт готовности serve до 40 с.
TIMEOUTS: Dict[str, float] = {"runtime-autostart": INNER_TIMEOUT_SECONDS}


def build_response(
    hook_id: str,
    profile: str,
    decision: str,
    reason_code: str,
    remedy: str = "",
    evidence_ref: Optional[str] = None,
    fmea: Optional[str] = None,
) -> Dict[str, object]:
    """Собрать вердикт; незарегистрированное значение — ошибка контракта (ValueError).

    ``fmea`` — ``None`` или GUID режима отказа из ``HOOK_FMEA``."""
    for field, value, allowed in (
        ("hook_id", hook_id, tuple(HOOKS)),
        ("profile", profile, PROFILES),
        ("decision", decision, DECISIONS),
        ("reason_code", reason_code, REASON_CODES),
    ):
        if value not in allowed:
            raise ValueError(
                f"{field} {value!r} is not registered; allowed: {', '.join(allowed)}"
            )
    if fmea is not None and fmea not in {guid for guid, _, _ in HOOK_FMEA.values()}:
        raise ValueError(
            f"fmea {fmea!r} is not a hook failure mode of the FMEA catalog"
        )
    return {
        "hook_id": hook_id,
        "profile": profile,
        "decision": decision,
        "reason_code": reason_code,
        "fmea": fmea,
        "remedy": remedy,
        "evidence_ref": evidence_ref,
    }


def project_root() -> Path:
    """Корень проекта по расположению модуля: ``<проект>/.claude/hooks/hook_response.py``."""
    return Path(__file__).resolve().parents[2]


def _policy_profile(policy: object) -> str:
    """Самый строгий профиль политики: базовый и все эскалации; неразбираемая политика — ``strict``."""
    if not isinstance(policy, dict):
        return STRICT_PROFILE
    escalations = policy.get("escalations", [])
    if policy.get("profile") not in PROFILES or not isinstance(escalations, list):
        return STRICT_PROFILE
    profiles: List[str] = [policy["profile"]]
    for item in escalations:
        if not isinstance(item, dict) or item.get("profile") not in PROFILES:
            return STRICT_PROFILE
        profiles.append(item["profile"])
    return max(profiles, key=PROFILES.index)


def read_profile(root: Path) -> str:
    """Действующий профиль из ``hook_policy``: нет файла или ключа — ``standard``; иначе самый строгий
    из базового и эскалаций; файл, который нельзя прочитать или разобрать, и неразбираемый ключ —
    ``strict``."""
    try:
        raw = (root / ".harness" / "project.json").read_text("utf-8")
    except FileNotFoundError:
        return DEFAULT_PROFILE
    except (OSError, ValueError):
        return STRICT_PROFILE
    try:
        data = json.loads(raw)
    except ValueError:
        return STRICT_PROFILE
    if not isinstance(data, dict):
        return STRICT_PROFILE
    if "hook_policy" not in data:
        return DEFAULT_PROFILE
    return _policy_profile(data["hook_policy"])


def decide_advisory(
    hook_id: str, profile: str, code: Optional[int], stderr: str
) -> Dict[str, object]:
    """Вердикт advisory-hook по всем строкам stderr: тело, которое проверяет несколько путей,
    печатает предупреждение и диагностику каждого. Код 0 и строка ``[internal-error]`` — warn
    ``internal-error``; иначе строки с префиксом hook — warn: remedy — их тексты, evidence_ref —
    все строки ``evidence_ref=`` (через перевод строки); без них — allow. Иной код, тайм-аут и сбой
    запуска — warn ``internal-error``. Advisory-hook не блокирует ни в одном профиле."""
    reason = HOOKS[hook_id][0]
    evidence = f".claude/hooks/{hook_id}.sh"
    lines = stderr.strip().splitlines()
    if code == 0:
        named = [
            (match.group(1), line[match.end() :])
            for line in lines
            if (match := REASON_PREFIX.match(line)) is not None
        ]
        if any(name == REASON_INTERNAL_ERROR for name, _ in named):
            return build_response(
                hook_id,
                profile,
                "warn",
                REASON_INTERNAL_ERROR,
                stderr.strip()[:REMEDY_LIMIT],
                evidence,
            )
        warnings = [text for name, text in named if name == reason]
        if not warnings:
            return build_response(hook_id, profile, "allow", REASON_OK)
        refs = [
            line[len(EVIDENCE_PREFIX) :].strip()
            for line in lines
            if line.startswith(EVIDENCE_PREFIX)
        ]
        remedy = "\n".join(warnings)[:REMEDY_LIMIT]
        return build_response(
            hook_id, profile, "warn", reason, remedy, "\n".join(refs) or evidence
        )
    detail = f"hook вернул код {code}" if code is not None else "hook не отработал"
    if lines:
        detail = f"{detail}: {stderr.strip()}"
    return build_response(
        hook_id, profile, "warn", REASON_INTERNAL_ERROR, detail[:REMEDY_LIMIT], evidence
    )


def decide(
    hook_id: str,
    profile: str,
    code: Optional[int],
    stderr: str,
    *,
    runtime: Optional[str] = None,
) -> Dict[str, object]:
    """Вердикт по коду возврата исходного сценария (``None`` — сценарий не запустился)."""
    if hook_id in ADVISORY_HOOKS:
        return decide_advisory(hook_id, profile, code, stderr)
    block_reason, critical = HOOKS[hook_id]
    named = REASON_PREFIX.match(stderr.lstrip())
    if named and named.group(1) in EXTRA_REASONS.get(hook_id, ()):
        block_reason = named.group(1)
    remedy = stderr.strip()[:REMEDY_LIMIT]
    evidence = f".claude/hooks/{hook_id}.sh"
    if code == 0:
        return build_response(hook_id, profile, "allow", REASON_OK)
    if (
        code == ASK_EXIT_CODE
        and named
        and named.group(1) in ASK_REASONS.get(hook_id, ())
    ):
        active_runtime = _detect_runtime(None) if runtime is None else runtime
        decision = "ask" if _supports_ask(active_runtime) else "block"
        return build_response(
            hook_id, profile, decision, named.group(1), remedy, evidence
        )
    if code == 2 and block_reason != REASON_OK:
        fmea: Optional[str] = None
        if named and named.group(1) == block_reason and block_reason in HOOK_FMEA:
            fmea, _, recovery = HOOK_FMEA[block_reason]
            remedy = recovery[:REMEDY_LIMIT]
        if not critical and profile == "minimal":
            note = "профиль minimal понижает блокировку до предупреждения"
            return build_response(
                hook_id,
                profile,
                "warn",
                block_reason,
                f"{note}: {remedy}",
                evidence,
                fmea,
            )
        return build_response(
            hook_id, profile, "block", block_reason, remedy, evidence, fmea
        )
    reason = f"hook вернул код {code}" if code is not None else "hook не отработал"
    if remedy:
        reason = f"{reason}: {remedy}"
    decision = "block" if critical else "warn"
    return build_response(
        hook_id, profile, decision, REASON_INTERNAL_ERROR, reason, evidence
    )


def _kill_process_tree(proc: subprocess.Popen[bytes]) -> None:
    """Прервать процесс hook и всех его потомков (включая Windows, где `proc.kill()` не трогает детей)."""
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
            return
        except (OSError, subprocess.TimeoutExpired):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def run_inner(
    command: Sequence[str], payload: bytes, timeout: Optional[float] = None
) -> Tuple[Optional[int], bytes, bytes]:
    """Запустить исходный сценарий с тем же stdin; код — ``None`` при сбое запуска или тайм-ауте.

    ``timeout`` по умолчанию — ``INNER_TIMEOUT_SECONDS``."""
    limit = INNER_TIMEOUT_SECONDS if timeout is None else timeout
    env = dict(os.environ, **{ENVELOPE_MARKER: "1"})
    try:
        proc = subprocess.Popen(
            list(command),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            start_new_session=sys.platform != "win32",
        )
    except OSError as exc:
        return None, b"", f"{exc}".encode("utf-8", "replace")
    try:
        stdout, stderr = proc.communicate(input=payload, timeout=limit)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        message = f"тайм-аут {limit} с: hook прерван"
        return None, b"", message.encode("utf-8")
    return proc.returncode, stdout, stderr


# Журнал срабатываний FMEA (ADR 0041, ADR 0046): формат описан в ``harness/fmea/triggers.py``,
# который этот stdlib-модуль не импортирует; тест сверяет путь и предел.
FMEA_JOURNAL = ".harness/.sandboxes/logs/fmea-triggers.jsonl"
FMEA_JOURNAL_BYTES = 256 * 1024
OBSERVED_EVENTS = frozenset(
    (
        "PreToolUse",
        "PostToolUse",
        "Stop",
        "SubagentStop",
        "EnterWorktree",
        "SessionStart",
        "SessionEnd",
        "BeforeTool",
        "AfterTool",
        "AfterAgent",
    )
)
OBSERVED_TOOLS = frozenset(
    (
        "Bash",
        "Write",
        "Edit",
        "MultiEdit",
        "NotebookEdit",
        "Skill",
        "apply_patch",
        "run_shell_command",
        "write_file",
        "replace",
        "activate_skill",
    )
)


def observation_root() -> Path:
    """The main checkout: a hook of an issue worktree reports where ``harness health`` reads."""
    root = project_root()
    # Read Git's own pointer files instead of starting `git`: hooks never spawn it.
    try:
        marker = root / ".git"
        if not marker.is_file():
            return root
        text = marker.read_text(encoding="utf-8").strip()
        if not text.startswith("gitdir:"):
            return root
        gitdir = (root / text.removeprefix("gitdir:").strip()).resolve()
        common = (
            gitdir / (gitdir / "commondir").read_text(encoding="utf-8").strip()
        ).resolve()
    except (OSError, ValueError):
        return root
    return common.parent if common.name == ".git" else root


def observed_runtime(event: object) -> str:
    """Which runtime ran the hook, by its documented signals; never by tool input."""
    return _detect_runtime(event)


def _open_fmea(path: Path) -> List[str]:
    """FMEA ids of the previous observation of a hook that no allow has recovered yet."""
    try:
        with path.open("rb") as stream:
            previous = json.loads(stream.read(4096))
    except (OSError, ValueError, RecursionError):
        return []
    opened = previous.get("fmea_open") if isinstance(previous, dict) else None
    return (
        [item for item in opened if isinstance(item, str)]
        if isinstance(opened, list)
        else []
    )


def journal_fmea(root: Path, records: List[Dict[str, object]]) -> None:
    """Append FMEA trigger or recovery records; rotate once the journal reached its cap."""
    if not records:
        return
    try:
        path = root / FMEA_JOURNAL
        try:
            if path.stat().st_size >= FMEA_JOURNAL_BYTES:
                path.replace(path.with_name(path.name + ".1"))
        except FileNotFoundError:
            pass
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, separators=(",", ":")) + "\n")
    except (OSError, ValueError, RuntimeError):
        pass  # The journal has no authority over the hook verdict.


def observe(response: Dict[str, object], body_executed: bool, payload: bytes) -> None:
    """Store one local verdict per hook without recording tool input, paths or messages.

    A verdict with ``fmea`` appends a trigger to the FMEA journal; the next allow of the same hook
    appends the recovery of every trigger the observation still holds open."""
    temporary: Optional[Path] = None
    journal: List[Dict[str, object]] = []
    root: Optional[Path] = None
    try:
        root = observation_root()
        directory = root / ".harness/.sandboxes/logs/hook-observations"
        if directory.resolve() != directory:
            return
        if not directory.parent.parent.is_dir():
            return
        directory.mkdir(parents=True, exist_ok=True)
        record = {
            field: response[field]
            for field in ("hook_id", "profile", "decision", "reason_code")
        }
        record["observed_at"] = datetime.now(timezone.utc).isoformat()
        record["body_executed"] = body_executed
        try:
            event = json.loads(payload)
        except (ValueError, RecursionError):
            event = None
        record["runtime"] = observed_runtime(event)
        if isinstance(event, dict):
            for source, field, values in (
                ("hook_event_name", "event", OBSERVED_EVENTS),
                ("tool_name", "tool", OBSERVED_TOOLS),
            ):
                value = event.get(source)
                if isinstance(value, str) and value in values:
                    record[field] = value
        path = directory / f"{response['hook_id']}.json"
        opened = _open_fmea(path)
        fmea = response.get("fmea")
        common = {"source": "hook", "hook_id": response["hook_id"]}
        if isinstance(fmea, str):
            opened = list(dict.fromkeys([*opened, fmea]))
            journal.append(
                {
                    "kind": "trigger",
                    **common,
                    "reason_code": response["reason_code"],
                    "fmea": fmea,
                    "decision": response["decision"],
                    "runtime": record["runtime"],
                    "event": record.get("event"),
                    "tool": record.get("tool"),
                    "at": record["observed_at"],
                }
            )
        elif response["decision"] == "allow":
            journal.extend(
                {
                    "kind": "recovery",
                    **common,
                    "fmea": item,
                    "runtime": record["runtime"],
                    "at": record["observed_at"],
                }
                for item in opened
            )
            opened = []
        record["fmea_open"] = opened
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=directory, delete=False
        ) as handle:
            temporary = Path(handle.name)
            json.dump(record, handle)
        temporary.replace(path)
    except (OSError, RuntimeError):
        pass  # Observation has no authority over the hook verdict.
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    if root is not None:
        journal_fmea(root, journal)


def emit(
    stdout: bytes,
    stderr: bytes,
    response: Dict[str, object],
    *,
    payload: bytes = b"",
    body_executed: bool = True,
    runtime: Optional[str] = None,
) -> int:
    """Передать вывод исходного сценария и вердикт; вернуть код возврата по decision."""
    observe(response, body_executed, payload)
    active_runtime = runtime
    if active_runtime is None:
        try:
            parsed = json.loads(payload) if payload else None
        except (ValueError, RecursionError):
            parsed = None
        active_runtime = observed_runtime(parsed)
    stdout_out, stderr_out, exit_code = _render_output(
        active_runtime, stdout, stderr, response
    )
    if stdout_out:
        sys.stdout.buffer.write(stdout_out)
        sys.stdout.buffer.flush()
    sys.stderr.buffer.write(stderr_out)
    sys.stderr.buffer.flush()
    return exit_code


def main(argv: List[str]) -> int:
    """``run <hook_id> <команда...>``; любой сбой самого конверта подчиняется критичности hook."""
    if len(argv) < 3 or argv[0] != "run" or argv[1] not in HOOKS:
        print(
            "hook_response.py: ожидается 'run <hook_id> <команда...>' с зарегистрированным hook_id",
            file=sys.stderr,
        )
        return 2
    hook_id = argv[1]
    critical = HOOKS[hook_id][1]
    try:
        payload = sys.stdin.buffer.read()
        try:
            raw_event = json.loads(payload) if payload else None
        except (ValueError, RecursionError):
            raw_event = None
        runtime = observed_runtime(raw_event)
        profile = read_profile(project_root())
        advisory = hook_id in ADVISORY_HOOKS
        if profile not in ACTIVE_PROFILES.get(hook_id, PROFILES):
            return emit(
                b"",
                b"",
                build_response(hook_id, profile, "allow", REASON_OK),
                payload=payload,
                body_executed=False,
                runtime=runtime,
            )
        inner_payload, parse_ok = _normalize_payload(runtime, payload)
        if not parse_ok:
            decision = "block" if critical else "warn"
            response = build_response(
                hook_id,
                profile,
                decision,
                REASON_INTERNAL_ERROR,
                "неразбираемый payload hook",
                f".claude/hooks/{hook_id}.sh",
            )
            return emit(
                b"",
                b"",
                response,
                payload=payload,
                body_executed=False,
                runtime=runtime,
            )
        default = ADVISORY_TIMEOUT_SECONDS if advisory else INNER_TIMEOUT_SECONDS
        timeout = TIMEOUTS.get(hook_id, default)
        code, out, err = run_inner(argv[2:], inner_payload, timeout)
        response = decide(
            hook_id, profile, code, err.decode("utf-8", "replace"), runtime=runtime
        )
        if advisory and response["reason_code"] == REASON_INTERNAL_ERROR:
            out = b""  # частичный вывод тела сломал бы протокол runtime
        return emit(out, err, response, payload=payload, runtime=runtime)
    except Exception as exc:  # критичный hook не должен открывать проход при сбое
        print(f"hook_response.py: внутренняя ошибка: {exc}", file=sys.stderr)
        return 2 if critical else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
