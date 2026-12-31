"""Общие помощники сценариев clean-room: команды harness, запуск процессов и проверка hooks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO, TYPE_CHECKING, TypedDict, Unpack

from harness.gate_runner.gate_runner import sanitise
from harness.health.hook_catalog import runtimes
from harness.seed_links import agents_rules_pointer
from harness.storage import storage_path

if TYPE_CHECKING:
    from harness.project.hooks.adapters.base import Adapter

ROOT = Path(__file__).resolve().parents[2]
HARNESS = [sys.executable, str(ROOT / "harness" / "bin" / "harness.py")]
INSTALL_GLOBAL = [sys.executable, str(ROOT / "bin" / "install-global.py")]


def _find_bash() -> str:
    """Путь к рабочему bash.

    На Windows голый `bash` может найти заглушку WSL в System32, которая без настроенного
    дистрибутива не работает, раньше bash из Git. Поэтому bash ищется от каталога установки Git;
    на остальных платформах достаточно `bash`.
    """
    if sys.platform != "win32":
        return "bash"
    git_exe = shutil.which("git")
    if git_exe:
        # git.exe lives at varying depths under the Git install root (cmd/, bin/, or
        # mingw64/bin/, depending on which one PATH finds first) - walk up rather than
        # assume a fixed depth, and stop at the first real bash.exe found.
        for ancestor in Path(git_exe).resolve().parents:
            for candidate in (
                ancestor / "bin" / "bash.exe",
                ancestor / "usr" / "bin" / "bash.exe",
            ):
                if candidate.is_file():
                    return str(candidate)
    return "bash"


BASH = _find_bash()

# Upper bound for one clean-room step. Every step is a short git, harness CLI or hook command; a
# hung step must fail the run and name the command instead of holding CI until the job timeout.
STEP_TIMEOUT_SECONDS = 300
# Hooks get a shorter bound than a full step; Git Bash + Python startup on loaded Windows runners
# needs more headroom than POSIX.
HOOK_TIMEOUT_SECONDS = 30 if sys.platform == "win32" else 10

# The scenarios commit to `master` of their throwaway projects. The installed Git hooks refuse that
# without a terminal; `project_hooks.check_git_hooks` checks the hooks with its own environment.
WITHOUT_GIT_HOOKS = {
    "GIT_CONFIG_COUNT": "1",
    "GIT_CONFIG_KEY_0": "core.hooksPath",
    "GIT_CONFIG_VALUE_0": "/dev/null",
}

# One clean-room command: a shell string or an argument list.
Command = str | Sequence[str | Path]
JsonReport = dict[str, object]


class StepOptions(TypedDict, total=False):
    """The ``subprocess.run`` options a clean-room step passes through."""

    timeout: float
    check: bool
    capture_output: bool
    text: bool
    encoding: str
    errors: str
    stdin: int | IO[str] | None
    stdout: int | None
    stderr: int | None
    input: str | bytes
    env: Mapping[str, str]
    cwd: Path | None


def run_step(
    cmd: Command, **kwargs: Unpack[StepOptions]
) -> subprocess.CompletedProcess[str]:
    """`subprocess.run` с ограничением времени: зависший шаг завершает прогон с именем команды.

    Остальные аргументы (`check`, `capture_output`, `input`, `env`, `cwd`) передаются без
    изменений, поэтому каждая проверка сохраняет свою семантику; явный `timeout` вызывающего
    кода имеет приоритет над `STEP_TIMEOUT_SECONDS`. Без явных `stdin` и `input` шаг получает
    `subprocess.DEVNULL`: иначе команда из терминала, например `harness init`, задаёт вопросы
    разработчику, и его ответ попадает в одноразовый проект. Команда `git` без явного `env` работает
    без hooks (`WITHOUT_GIT_HOOKS`).
    """
    kwargs.setdefault("timeout", STEP_TIMEOUT_SECONDS)
    if not isinstance(cmd, str) and cmd[0] == "git":
        kwargs.setdefault("env", {**os.environ, **WITHOUT_GIT_HOOKS})
    if "input" not in kwargs:
        kwargs.setdefault("stdin", subprocess.DEVNULL)
    try:
        return subprocess.run(cmd, **kwargs)
    except subprocess.TimeoutExpired:
        shown = cmd if isinstance(cmd, str) else subprocess.list2cmdline(map(str, cmd))
        sys.exit(f"clean-room step timed out after {kwargs['timeout']}s: {shown}")


def run_health(repo: Path) -> None:
    """Сохранить полный health-отчёт, вывести счётчики и причины только при ошибке."""
    command = HARNESS + ["health", str(repo), "--json"]
    result = run_step(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    logs = storage_path(ROOT, "logs")
    logs.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=logs,
        prefix=f"clean-room-health-{repo.name}-",
        suffix=".log",
        delete=False,
    ) as log:
        log.write(
            sanitise(
                f"$ {subprocess.list2cmdline(command)}\nexit_code={result.returncode}\n"
                + result.stdout
                + ("\nstderr:\n" + result.stderr if result.stderr else "")
            )
        )
        log_path = Path(log.name)

    report = None
    code = result.returncode
    try:
        parsed = json.loads(result.stdout)
        summary = "ok={ok} warn={warn} fail={fail} skipped={skipped}".format(
            **parsed["summary"]
        )
        report = parsed
    except (json.JSONDecodeError, KeyError, TypeError):
        summary = "invalid health JSON report"
        code = code or 1
    print(
        f"[health] {repo.name}: {'FAIL' if code else 'PASS'} {summary}; log: {log_path}",
        flush=True,
    )
    if code:
        if report is not None:
            for check in report["checks"]:
                if check["status"] == "fail":
                    print(
                        sanitise(f"{check['id']}: {check['message']}"), file=sys.stderr
                    )
        if result.stderr.strip():
            print(
                sanitise(result.stderr.strip().splitlines()[-1])[:500], file=sys.stderr
            )
        else:
            print(
                f"health command exited with code {code}; full report: {log_path}",
                file=sys.stderr,
            )
        raise SystemExit(code)


def run_ok(cmd: Command, quiet: bool = False, quiet_all: bool = False) -> None:
    """Запустить команду, которая обязана пройти; при сбое завершиться её кодом выхода, как `set -e`."""
    stdout = subprocess.DEVNULL if (quiet or quiet_all) else None
    stderr = subprocess.DEVNULL if quiet_all else None
    # No stdin: started from a terminal, `init` would otherwise prompt for the tracker.
    result = run_step(
        cmd, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, check=False
    )
    if result.returncode != 0:
        sys.exit(result.returncode)


def run_fails(cmd: Command, quiet: bool = False, quiet_all: bool = False) -> bool:
    """Запустить команду, которая должна упасть; вернуть `True`, если она упала."""
    stdout = subprocess.DEVNULL if (quiet or quiet_all) else None
    stderr = subprocess.DEVNULL if quiet_all else None
    result = run_step(cmd, stdout=stdout, stderr=stderr, check=False)
    return result.returncode != 0


def fail_output(cmd: Command) -> str:
    """Запустить команду, которая обязана упасть, и вернуть её stdout и stderr вместе."""
    result = run_step(cmd, capture_output=True, text=True, check=False)
    if result.returncode == 0:
        sys.exit("command unexpectedly succeeded: " + " ".join(map(str, cmd)))
    return str(result.stdout) + str(result.stderr)


def capture(cmd: Command) -> str:
    """Запустить команду, которая обязана пройти, и вернуть её stdout."""
    return str(run_step(cmd, capture_output=True, text=True, check=True).stdout)


def _report(text: str) -> JsonReport:
    report: object = json.loads(text)
    if not isinstance(report, dict):
        sys.exit("health --json output is not a JSON object")
    return report


def fail_json(cmd: Command) -> JsonReport:
    """Запустить `harness health ... --json`, которая обязана упасть, и разобрать её JSON stdout."""
    result = run_step(cmd, capture_output=True, text=True, check=False)
    if result.returncode == 0:
        sys.exit("command unexpectedly succeeded: " + " ".join(map(str, cmd)))
    return _report(result.stdout)


def capture_json(cmd: Command) -> JsonReport:
    """Запустить `harness health ... --json`, которая обязана пройти, и разобрать её JSON stdout."""
    return _report(capture(cmd))


def find_check(report: JsonReport, check_id: str) -> JsonReport:
    """Найти проверку по стабильному `id` в отчёте `harness health --json`."""
    checks = report.get("checks")
    for check in checks if isinstance(checks, list) else []:
        if isinstance(check, dict) and check.get("id") == check_id:
            return check
    sys.exit(f"health --json report has no check with id {check_id!r}")


def commit_map_for(brief: JsonReport, commit_sha: str) -> list[dict[str, object]]:
    """Обязательный `commit_map` отчёта developer для кандидата из одного коммита."""
    plan = brief.get("commit_plan")
    return [
        {"commit_sha": commit_sha, "plan_entry_id": entry["id"]}
        for entry in (plan if isinstance(plan, list) else [])
        if isinstance(entry, dict)
    ]


def spec_criteria(brief: JsonReport) -> list[dict[str, str]]:
    """Строки Spec Review, где каждый критерий brief выполнен: их требует полное review."""
    criteria = brief["definition_of_done"]
    return [
        {"criterion": criterion, "status": "met", "evidence": "clean-room check passed"}
        for criterion in (criteria if isinstance(criteria, list) else [])
    ]


def fill_agents(repo: Path) -> None:
    """Заменить незаполненные маркеры `{{...}}` в AGENTS.md проекта на `N/A`."""
    agents = repo / "AGENTS.md"
    agents.write_text(
        re.sub(r"{{[^{}\n]+}}", "N/A", agents.read_text(encoding="utf-8")),
        encoding="utf-8",
    )


def count_skill_files(skills_dir: Path) -> int:
    """Число файлов SKILL.md под каталогом скиллов."""
    return sum(1 for p in skills_dir.rglob("SKILL.md") if p.is_file())


def hook_adapter(runtime: str) -> Adapter:
    """Описание ИИ, по которому harness создаёт его настройки hooks."""
    return next(item for item in runtimes() if item.runtime == runtime)


def hook_command(project: Path, runtime: str, event: str, tool: str = "") -> str:
    """Команда hook-а из настроек ИИ, которые установил harness; "" — событие не подключено."""
    adapter = hook_adapter(runtime)
    document = json.loads((project / adapter.config).read_text(encoding="utf-8"))
    native = adapter.events.get(event, event)
    for group in document[adapter.hooks_key].get(native, []):
        matcher = str(group.get("matcher", ""))
        if not matcher or re.fullmatch(matcher, tool):
            return str(group.get("hooks", [group])[0]["command"])
    return ""


def run_hook(
    project: Path,
    payload: JsonReport,
    *,
    runtime: str = "claude",
    env_overrides: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Отдать событие команде hook-а так, как это делает ИИ: по его файлу настроек.

    Поведение проверяется на установленных файлах, а не выводится из файлов, созданных harness."""
    event = str(payload.get("hook_event_name") or payload.get("hookEventName"))
    call = payload.get("toolCall")
    tool = call["name"] if isinstance(call, dict) else payload.get("tool_name", "")
    command = hook_command(project, runtime, event, str(tool))
    if not command:
        sys.exit(f"{runtime}: {event} of {tool!r} reaches no hook")
    env = {k: v for k, v in os.environ.items() if not k.endswith("_PROJECT_DIR")}
    # The hooks must not ask this machine's user to approve a refused action.
    env["XDG_STATE_HOME"] = os.devnull
    env |= dict.fromkeys(hook_adapter(runtime).project_variables, str(project))
    return run_step(
        [BASH, "-c", command],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**env, **(env_overrides or {})},
        cwd=project,
        timeout=HOOK_TIMEOUT_SECONDS,
        check=False,
    )


def assert_rule_link(doc: Path, rule: Path, label: str) -> None:
    """Проверить, что документ ровно один раз ссылается на установленное правило."""
    text = doc.read_text(encoding="utf-8")
    links = re.findall(rf"\[[^\]]+\]\(([^)]*{re.escape(rule.name)})\)", text)
    if len(links) != 1 or (doc.parent / links[0]).resolve() != rule.resolve():
        sys.exit(f"{label} does not reach the installed rule {rule.name}")


def apply_patch(patch: str, cwd: Path) -> None:
    """Apply a reviewed patch with `git apply`, whatever line ending the target file has.

    A Windows checkout writes CRLF and a seed copy keeps LF, while the patch text is LF; the
    patch is fed as bytes so Python does not translate it, and context lines are matched with
    `--ignore-whitespace`, which also covers a CR before the line end."""
    run_step(
        ["git", "apply", "--ignore-whitespace", "-"],
        input=patch.encode("utf-8"),
        cwd=cwd,
        check=True,
    )


def starts_with_text(data: bytes, text: str) -> bool:
    """True when `data` starts with `text`, whatever line ending the platform wrote it with.

    A fixture written with `write_text` carries CRLF on Windows, while the expected text is LF."""
    return data.replace(b"\r\n", b"\n").startswith(text.encode("utf-8"))


LANGUAGE_RULES = ("technical-english.md", "technical-russian.md")


def check_language_rules(project: Path) -> None:
    """Проверить доставку языковых правил и путь к ним для Claude Code и Codex (#1249).

    Правила — managed-файлы `.claude/rules/`, которые Claude Code грузит сам; Codex читает их по
    указателю из `AGENTS.md`. Старого контракта в `.harness/instructions/` нет."""
    lock = json.loads((project / ".harness/harness.lock").read_text(encoding="utf-8"))
    for name in LANGUAGE_RULES:
        rule = project / ".claude/rules" / name
        if not rule.is_file():
            sys.exit(f"standard install did not deliver the language rule {name}")
        delivered = rule.read_bytes()
        if delivered != (ROOT / "harness/project/rules" / name).read_bytes():
            sys.exit(f"installed language rule differs from its source: {name}")
        if (
            lock["files"].get(f".claude/rules/{name}")
            != hashlib.sha256(delivered).hexdigest()
        ):
            sys.exit(f"language rule is not managed by the snapshot lock: {name}")
    if list((project / ".harness").rglob("technical-english.md")):
        sys.exit("installation still contains the old technical-English contract")
    if not agents_rules_pointer((project / "AGENTS.md").read_text(encoding="utf-8")):
        sys.exit("AGENTS.md does not point Codex to the runtime rules")
