"""Read-only user sandbox configuration checks; never launch or configure an agent."""

from __future__ import annotations

import json
import os
import shutil
import tomllib
from collections.abc import Callable
from pathlib import Path

from ..context import HealthContext
from ..model import CheckResult, Fix, JsonObject

_CODEX_SNIPPET = """sandbox_mode = "workspace-write"

[sandbox_workspace_write]
network_access = true"""

_CLAUDE_SNIPPET = """{
  "sandbox": {
    "enabled": true,
    "network": {
      "allowAllUnixSockets": true
    }
  }
}"""

_GEMINI_SNIPPET = """{
  "tools": {
    "sandbox": true
  }
}"""

_ANTIGRAVITY_SNIPPET = """{
  "agentMode": "auto",
  "enableTerminalSandbox": true,
  "permissions": {
    "allow": [
      "write_file(/run/user/1000/harness)",
      "write_file(/tmp/harness-1000)"
    ]
  }
}"""


def _runtime_label(runtime: str) -> str:
    if runtime == "codex":
        return "Codex"
    if runtime == "gemini":
        return "Gemini CLI"
    if runtime == "antigravity":
        return "Antigravity CLI"
    return "Claude Code"


def _gemini_config_path() -> Path:
    configured = os.environ.get("GEMINI_CLI_HOME")
    root = (
        Path(configured).expanduser() / ".gemini"
        if configured
        else Path.home() / ".gemini"
    )
    return root / "settings.json"


def _antigravity_config_path() -> Path:
    configured = os.environ.get("ANTIGRAVITY_CLI_HOME")
    root = (
        Path(configured).expanduser() / ".gemini" / "antigravity-cli"
        if configured
        else Path.home() / ".gemini" / "antigravity-cli"
    )
    return root / "settings.json"


def _config_path(variable: str, directory: str, filename: str) -> Path:
    configured = os.environ.get(variable)
    root = Path(configured).expanduser() if configured else Path.home() / directory
    return root / filename


def _read_settings(path: Path) -> JsonObject | str:
    """Return data or a safe diagnostic, never parser exceptions containing config values."""
    try:
        text = path.read_text(encoding="utf-8")
        data = tomllib.loads(text) if path.suffix == ".toml" else json.loads(text)
    except FileNotFoundError:
        return "файл отсутствует"
    except OSError:
        return "файл недоступен для чтения"
    except (ValueError, RecursionError):
        return "файл не является корректным TOML/JSON в UTF-8"
    if not isinstance(data, dict):
        return "ожидался объект настроек"
    return data


def _result(
    runtime: str, path: Path, settings: JsonObject | str, *, valid: bool, snippet: str
) -> CheckResult:
    label = _runtime_label(runtime)
    message = (
        f"{label}: {settings} ({path})"
        if isinstance(settings, str)
        else f"{label}: пользовательские настройки песочницы не настроены для локальных сокетов ({path})"
    )
    if runtime == "gemini":
        valid_msg = f"{label}: пользовательские настройки песочницы заданы ({path})"
        invalid_msg = (
            f"{label}: {settings} ({path})"
            if isinstance(settings, str)
            else f"{label}: песочница не включена в пользовательских настройках ({path})"
        )
        note = "Включите tools.sandbox или security.toolSandboxing для изоляции инструментов."
    elif runtime == "antigravity":
        valid_msg = f"{label}: пользовательские настройки терминальной песочницы заданы ({path})"
        invalid_msg = (
            f"{label}: {settings} ({path})"
            if isinstance(settings, str)
            else f"{label}: терминальная песочница не настроена в пользовательских настройках ({path})"
        )
        note = "Включите enableTerminalSandbox или agentMode: auto и добавьте write_file(...) для сокета runtime."
    else:
        valid_msg = f"{label}: пользовательские настройки песочницы для локальных сокетов заданы ({path})"
        invalid_msg = message
        note = (
            "network_access = true разрешает также внешнюю сеть."
            if runtime == "codex"
            else "allowAllUnixSockets разрешает все Unix-сокеты; правила внешних доменов не меняются. "
            "Если задано sandbox.filesystem.disabled, установите false."
        )
    return CheckResult(
        id=f"environment.{runtime}_sandbox",
        group="environment",
        status="ok" if valid else "warn",
        message=valid_msg if valid else invalid_msg,
        fix=None
        if valid
        else Fix(
            text=f"в {path} добавьте или измените настройки, сохранив остальные поля:\n"
            f"{snippet}\n"
            "Начните новую сессию агента и повторите harness health. " + note
        ),
    )


def _uninstalled(runtime: str) -> CheckResult:
    return CheckResult(
        id=f"environment.{runtime}_sandbox",
        group="environment",
        status="skipped",
        message=f"{runtime}: утилита и пользовательский конфиг отсутствуют",
    )


def check_codex_sandbox(context: HealthContext) -> CheckResult:
    """Check the requested workspace-write and network baseline in the user's Codex config."""
    path = _config_path("CODEX_HOME", ".codex", "config.toml")
    if shutil.which("codex") is None and not path.exists():
        return _uninstalled("codex")
    settings = _read_settings(path)
    valid = False
    if isinstance(settings, dict):
        workspace = settings.get("sandbox_workspace_write")
        valid = (
            settings.get("sandbox_mode") == "workspace-write"
            and isinstance(workspace, dict)
            and workspace.get("network_access") is True
        )
    return _result("codex", path, settings, valid=valid, snippet=_CODEX_SNIPPET)


def check_claude_sandbox(context: HealthContext) -> CheckResult:
    """Check Claude's filesystem sandbox and permission to use local Unix sockets."""
    path = _config_path("CLAUDE_CONFIG_DIR", ".claude", "settings.json")
    if shutil.which("claude") is None and not path.exists():
        return _uninstalled("claude")
    settings = _read_settings(path)
    valid = False
    if isinstance(settings, dict):
        sandbox = settings.get("sandbox")
        if isinstance(sandbox, dict):
            network = sandbox.get("network")
            filesystem = sandbox.get("filesystem", {})
            valid = (
                sandbox.get("enabled") is True
                and isinstance(network, dict)
                and network.get("allowAllUnixSockets") is True
                and isinstance(filesystem, dict)
                and filesystem.get("disabled", False) is False
            )
    return _result("claude", path, settings, valid=valid, snippet=_CLAUDE_SNIPPET)


def _expand(value: str) -> Path:
    """Expand a leading `~` against the same home directory the config lookup uses."""
    if value == "~" or value.startswith(("~/", "~\\")):
        return Path.home() / value[2:]
    return Path(value)


def _project_cache(repo: Path) -> str | None:
    """`[tool.uv] cache-dir` of the project's pyproject.toml, when it is a string."""
    try:
        data = tomllib.loads((repo / "pyproject.toml").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    tool = data.get("tool")
    uv = tool.get("uv") if isinstance(tool, dict) else None
    value = uv.get("cache-dir") if isinstance(uv, dict) else None
    return value if isinstance(value, str) and value else None


def _uv_cache_dir(repo: Path) -> Path:
    """The directory `uv` writes its cache to: UV_CACHE_DIR, else `[tool.uv] cache-dir` of the project,
    else XDG_CACHE_HOME/uv or ~/.cache/uv. A relative path is relative to the project."""
    configured = os.environ.get("UV_CACHE_DIR") or _project_cache(repo)
    if configured:
        return Path(os.path.abspath(repo / _expand(configured)))
    xdg = os.environ.get("XDG_CACHE_HOME")
    base = _expand(xdg) if xdg else Path.home() / ".cache"
    return base / "uv"


def _inside(cache: Path, repo: Path) -> bool:
    """True when the cache lies under the project, which a sandbox may write by default."""
    return Path(os.path.abspath(repo)) in Path(os.path.abspath(cache)).parents


def _covers(entries: object, cache: Path) -> bool:
    """True when the cache directory is one of the absolute paths or lies under one."""
    if not isinstance(entries, list):
        return False
    target = Path(os.path.abspath(cache))
    for entry in entries:
        if not isinstance(entry, str):
            continue
        root = Path(os.path.normpath(_expand(entry)))
        if root.is_absolute() and (target == root or root in target.parents):
            return True
    return False


def _claude_cache_verdict(settings: JsonObject, cache: Path) -> str:
    sandbox = settings.get("sandbox")
    if not isinstance(sandbox, dict) or sandbox.get("enabled") is not True:
        return "unrestricted"
    filesystem = sandbox.get("filesystem", {})
    if not isinstance(filesystem, dict):
        return "missing"
    if filesystem.get("disabled", False) is True:
        return "unrestricted"
    return "writable" if _covers(filesystem.get("allowWrite"), cache) else "missing"


def _codex_cache_verdict(settings: JsonObject, cache: Path) -> str:
    if settings.get("sandbox_mode") != "workspace-write":
        return "unrestricted"
    workspace = settings.get("sandbox_workspace_write")
    roots = workspace.get("writable_roots") if isinstance(workspace, dict) else None
    return "writable" if _covers(roots, cache) else "missing"


def _gemini_sandbox_enabled(settings: JsonObject) -> bool:
    tools = settings.get("tools")
    if isinstance(tools, dict):
        sandbox = tools.get("sandbox")
        if sandbox is True:
            return True
        if (
            isinstance(sandbox, str)
            and sandbox.strip()
            and sandbox.strip().lower() != "false"
        ):
            return True
        if isinstance(sandbox, dict) and sandbox.get("enabled") is True:
            return True
    security = settings.get("security")
    if isinstance(security, dict) and security.get("toolSandboxing") is True:
        return True
    return False


def check_gemini_sandbox(context: HealthContext) -> CheckResult:
    """Check Gemini CLI's sandbox configuration in `~/.gemini/settings.json` (ADR 0050)."""
    del context
    path = _gemini_config_path()
    if shutil.which("gemini") is None and not path.exists():
        return _uninstalled("gemini")
    settings = _read_settings(path)
    valid = isinstance(settings, dict) and _gemini_sandbox_enabled(settings)
    return _result("gemini", path, settings, valid=valid, snippet=_GEMINI_SNIPPET)


def _gemini_cache_verdict(settings: JsonObject, cache: Path) -> str:
    if not _gemini_sandbox_enabled(settings):
        return "unrestricted"
    tools = settings.get("tools")
    candidates: list[object] = []
    if isinstance(tools, dict):
        if isinstance(top := tools.get("sandboxAllowedPaths"), list):
            candidates.extend(top)
        sandbox = tools.get("sandbox")
        if isinstance(sandbox, dict) and isinstance(
            nested := sandbox.get("allowedPaths"), list
        ):
            candidates.extend(nested)
    return "writable" if _covers(candidates, cache) else "missing"


def _antigravity_sandbox_enabled(settings: JsonObject) -> bool:
    explicit = settings.get("enableTerminalSandbox")
    sandbox = settings.get("sandbox")
    sandbox_flag = sandbox is True or (
        isinstance(sandbox, dict) and sandbox.get("enabled") is True
    )
    if explicit is True or sandbox_flag:
        return True
    if explicit is False:
        return False
    return settings.get("agentMode") == "auto"


def _uses_external_antigravity_worker(context: HealthContext) -> bool:
    """True when `backend-orchestration` assigns any `external` role to `antigravity`."""
    if not context.orchestration_enabled():
        return False
    config_path = context.repo / ".harness" / "orchestration.json"
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    if not isinstance(data, dict):
        return False
    plans = data.get("assignment_plans")
    if not isinstance(plans, dict):
        return False
    for plan in plans.values():
        if not isinstance(plan, dict) or plan.get("transport") != "external":
            continue
        default = plan.get("default_runtime")
        if isinstance(default, str):
            if default == "antigravity":
                return True
            continue
        runtimes = plan.get("runtimes")
        if isinstance(runtimes, dict) and "antigravity" in runtimes:
            return True
    return False


def _antigravity_external_worker_result(
    path: Path, settings: JsonObject | str, repo: Path
) -> CheckResult:
    """Validate Antigravity CLI settings for external ACP workers in linked worktrees (#1522)."""
    check_id = "environment.antigravity_sandbox"
    reasons: list[str] = []
    if isinstance(settings, dict):
        if _antigravity_sandbox_enabled(settings):
            reasons.append(
                "включена терминальная песочница (enableTerminalSandbox/agentMode)"
            )
        if settings.get("allowNonWorkspaceAccess") is not True:
            reasons.append("allowNonWorkspaceAccess не установлен в true")
        if not reasons:
            return CheckResult(
                id=check_id,
                group="environment",
                status="ok",
                message=(
                    "Antigravity CLI: настройки совместимы с внешними воркерами в linked "
                    f"worktree (терминальная песочница отключена, allowNonWorkspaceAccess=true) ({path})"
                ),
            )
        message = (
            "Antigravity CLI: настройки блокируют запись внешних воркеров из linked "
            f"worktree ({'; '.join(reasons)}) ({path})"
        )
    else:
        message = (
            f"Antigravity CLI: {settings} ({path}); без настроек внешние воркеры в "
            "linked worktree могут не пройти write-probe"
        )
    snippet = json.dumps(
        {
            "allowNonWorkspaceAccess": True,
            "enableTerminalSandbox": False,
            "trustedWorkspaces": [str(repo.resolve())],
        },
        indent=2,
        ensure_ascii=False,
    )
    return CheckResult(
        id=check_id,
        group="environment",
        status="warn",
        message=message,
        fix=Fix(
            text=(
                f"в {path} отключите терминальную песочницу и разрешите доступ вне рабочей "
                f"директории, сохранив остальные поля:\n{snippet}\n"
                "Без этого `antigravity_worker.py` в linked worktree падает на "
                "`worker_write_probe.py` (`exit_code=127` или `Errno 30: Read-only file system` "
                "для `.harness/.sandboxes/scratch/inbox` и `.git`). Если используется "
                "изолированный профиль-обёртка (например, `agywork` с отдельным `HOME`), "
                "обновите `settings.json` этого профиля (и при проверке задайте "
                "`ANTIGRAVITY_CLI_HOME=<home-профиля>`), затем повторите `harness health`."
            )
        ),
    )


def _antigravity_write_rules(settings: JsonObject) -> list[str]:
    permissions = settings.get("permissions")
    if not isinstance(permissions, dict):
        return []
    allow = permissions.get("allow")
    if not isinstance(allow, list):
        return []
    paths: list[str] = []
    for entry in allow:
        if (
            isinstance(entry, str)
            and entry.startswith("write_file(")
            and entry.endswith(")")
        ):
            target = entry[len("write_file(") : -1].strip()
            if target:
                paths.append(target)
    return paths


def check_antigravity_sandbox(context: HealthContext) -> CheckResult:
    """Check Antigravity CLI's terminal sandbox settings in `~/.gemini/antigravity-cli/settings.json`."""
    path = _antigravity_config_path()
    if shutil.which("agy") is None and not path.exists():
        return _uninstalled("antigravity")
    settings = _read_settings(path)
    if _uses_external_antigravity_worker(context):
        return _antigravity_external_worker_result(path, settings, context.repo)
    valid = isinstance(settings, dict) and _antigravity_sandbox_enabled(settings)
    return _result(
        "antigravity", path, settings, valid=valid, snippet=_ANTIGRAVITY_SNIPPET
    )


def _antigravity_cache_verdict(settings: JsonObject, cache: Path) -> str:
    if not _antigravity_sandbox_enabled(settings):
        return "unrestricted"
    write_paths = _antigravity_write_rules(settings)
    if "*" in write_paths:
        return "writable"
    return "writable" if _covers(write_paths, cache) else "missing"


def _uv_cache_result(
    runtime: str, path: Path, settings: JsonObject | str, cache: Path, verdict: str
) -> CheckResult:
    label = _runtime_label(runtime)
    check_id = f"environment.{runtime}_uv_cache"
    if verdict != "missing" and isinstance(settings, dict):
        message = (
            f"{label}: кеш uv {cache} доступен для записи из песочницы ({path})"
            if verdict == "writable"
            else f"{label}: песочница не ограничивает запись, кеш uv {cache} доступен ({path})"
        )
        return CheckResult(
            id=check_id, group="environment", status="ok", message=message
        )
    if runtime == "codex":
        snippet = (
            f"[sandbox_workspace_write]\nwritable_roots = [{json.dumps(str(cache))}]"
        )
    elif runtime == "gemini":
        snippet = json.dumps({"tools": {"sandboxAllowedPaths": [str(cache)]}}, indent=2)
    elif runtime == "antigravity":
        snippet = json.dumps(
            {"permissions": {"allow": [f"write_file({cache})"]}}, indent=2
        )
    else:
        snippet = json.dumps(
            {"sandbox": {"filesystem": {"allowWrite": [str(cache)]}}}, indent=2
        )
    return CheckResult(
        id=check_id,
        group="environment",
        status="warn",
        message=f"{label}: {settings} ({path})"
        if isinstance(settings, str)
        else f"{label}: кеш uv {cache} не разрешён для записи из песочницы ({path})",
        fix=Fix(
            text=f"в {path} добавьте путь в список, сохранив остальные поля и уже заданные пути:\n"
            f"{snippet}\n"
            "Начните новую сессию агента и повторите harness health. Без этого `uv sync` "
            "(например, в `make verify`) падает с «Read-only file system». Разрешение "
            "действует на все команды песочницы, не только на uv."
        ),
    )


def _uv_cache_check(
    runtime: str,
    path: Path,
    judge: Callable[[JsonObject, Path], str],
    repo: Path,
    *,
    binary: str | None = None,
) -> CheckResult:
    if shutil.which(binary or runtime) is None and not path.exists():
        return CheckResult(
            id=f"environment.{runtime}_uv_cache",
            group="environment",
            status="skipped",
            message=f"{runtime}: утилита и пользовательский конфиг отсутствуют",
        )
    cache = _uv_cache_dir(repo)
    if _inside(cache, repo):
        label = _runtime_label(runtime)
        return CheckResult(
            id=f"environment.{runtime}_uv_cache",
            group="environment",
            status="ok",
            message=f"{label}: кеш uv {cache} внутри проекта, песочница разрешает запись в рабочий каталог",
        )
    settings = _read_settings(path)
    verdict = judge(settings, cache) if isinstance(settings, dict) else "missing"
    return _uv_cache_result(runtime, path, settings, cache, verdict)


def check_codex_uv_cache(context: HealthContext) -> CheckResult:
    """Check that the Codex workspace-write sandbox may write the `uv` cache."""
    path = _config_path("CODEX_HOME", ".codex", "config.toml")
    return _uv_cache_check("codex", path, _codex_cache_verdict, context.repo)


def check_claude_uv_cache(context: HealthContext) -> CheckResult:
    """Check that the Claude Code filesystem sandbox may write the `uv` cache."""
    path = _config_path("CLAUDE_CONFIG_DIR", ".claude", "settings.json")
    return _uv_cache_check("claude", path, _claude_cache_verdict, context.repo)


def check_gemini_uv_cache(context: HealthContext) -> CheckResult:
    """Check that the Gemini CLI sandbox may write the `uv` cache."""
    path = _gemini_config_path()
    return _uv_cache_check("gemini", path, _gemini_cache_verdict, context.repo)


def check_antigravity_uv_cache(context: HealthContext) -> CheckResult:
    """Check that the Antigravity CLI terminal sandbox may write the `uv` cache."""
    path = _antigravity_config_path()
    return _uv_cache_check(
        "antigravity", path, _antigravity_cache_verdict, context.repo, binary="agy"
    )
