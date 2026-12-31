"""`harness health` reports the `hooks.policy` check of the installed project hooks."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from harness.health import registry
from harness.health.hook_catalog import HOOKS_DIR, rules, runtimes
from harness.health.hook_settings import bindings, delivered, unwired
from harness.json_types import JsonObject
from tests.conftest import find_bash
from tests.core.hooks.support import payload, tool_call
from tests.core.test_uninstall import copy_installed_repo, git, harness

SETTINGS = ".claude/settings.local.json"
CODEX = ".codex/hooks.json"
PROJECT_JSON = ".harness/project.json"
POLICY_FILE = ".harness/hook-policy.json"
POLICY_DRIFT = f"дрейф: {POLICY_FILE} не совпадает с effective policy"
BASH = find_bash()
needs_bash = pytest.mark.skipif(shutil.which(BASH) is None, reason="hooks need bash")


@pytest.fixture(scope="module")
def _installed_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One `harness init --capability engineering-suite` tree per module, copied per test."""
    root = tmp_path_factory.mktemp("hooks-policy-template") / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    result = harness("init", str(root), "--capability", "engineering-suite")
    assert result.returncode == 0, result.stderr
    return root


@pytest.fixture
def repo(tmp_path: Path, _installed_template: Path) -> Path:
    return copy_installed_repo(_installed_template, tmp_path / "project")


def check(repo: Path, check_id: str = "hooks.policy") -> JsonObject:
    """The entry of a check in `harness health --json`."""
    result = harness("health", str(repo), "--json")
    report = json.loads(result.stdout)
    found: JsonObject = next(c for c in report["checks"] if c["id"] == check_id)
    return found


def standalone(repo: Path) -> str:
    """The message of the check that runs without the templates of the package."""
    report = registry.run(repo)
    return next(c.message for c in report.checks if c.id == "hooks.policy")


def describe(repo: Path, hook: str) -> JsonObject:
    """`harness health --hook <id> --json`."""
    result = harness("health", str(repo), "--hook", hook, "--json")
    assert result.returncode == 0, result.stderr
    found: JsonObject = json.loads(result.stdout)
    return found


def load(repo: Path, relative: str) -> JsonObject:
    document: JsonObject = json.loads((repo / relative).read_text(encoding="utf-8"))
    return document


def save(repo: Path, relative: str, document: JsonObject) -> None:
    text = json.dumps(document, indent=2) + "\n"
    (repo / relative).write_text(text, encoding="utf-8")


def set_policy(repo: Path, policy: JsonObject | None) -> None:
    project = load(repo, PROJECT_JSON)
    project.pop("hook_policy", None)
    save(repo, PROJECT_JSON, project | ({"hook_policy": policy} if policy else {}))


def test_an_installed_project_is_protected_for_every_ai(repo: Path) -> None:
    result = check(repo)

    assert (result["group"], result["status"]) == ("hooks", "ok")
    message = result["message"]
    assert "профиль standard (.harness/project.json)" in message
    for runtime, critical in (
        ("claude", "12/12"),
        ("codex", "11/11"),
        ("gemini", "11/11"),
        ("antigravity", "11/11"),
        ("cursor", "11/11"),
        ("grok", "11/11"),
    ):
        assert f"{runtime}: критических hooks подключено {critical}" in message
    # Чего ИИ не сообщает hook-у, названо вместе с проверкой, которая это заменяет.
    assert "claude: нет события" not in message
    _, _, codex = message.partition("codex: нет события или действия: ")
    assert (
        "check-worktree-branch-name (worktree; вне hook: batch create по branch_pattern)"
        in codex
    )
    assert "дрейф" not in message and POLICY_FILE not in message
    assert "дрейф не проверен" in standalone(repo)


def test_the_settings_of_every_ai_wire_exactly_what_its_rules_need(repo: Path) -> None:
    for adapter in runtimes():
        document = load(repo, adapter.config)
        wired = {event for event, _, _ in bindings(document, adapter)}
        needed = {event for rule in rules() for event in delivered(rule, adapter)}
        assert wired == needed, adapter.runtime
        assert not [r.hook_id for r in rules() if unwired(document, adapter, r)]


def run_hook(checkout: Path, runtime: str, command: str) -> int:
    """Hook, который ИИ запускает перед командой оболочки."""
    raw = payload(
        runtime,
        "PreToolUse",
        str(checkout),
        tool_call(runtime, command, checkout),
    )
    env = {k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"}
    guard = str(checkout / HOOKS_DIR / "guard.sh")
    return subprocess.run(
        [BASH, guard, runtime, "PreToolUse"],
        input=raw,
        capture_output=True,
        check=False,
        cwd=checkout,
        env=env,
    ).returncode


@needs_bash
def test_health_explains_a_hook_and_shows_its_last_decision(
    repo: Path, tmp_path: Path
) -> None:
    hook = "check-branch-name"
    before = describe(repo, hook)
    assert before["last_observation"] is None
    assert before["script"] == f"{HOOKS_DIR}/branch_names.py"
    codex = before["runtimes"]["codex"]
    assert codex["config"] == CODEX
    [binding] = codex["bindings"]
    assert (binding["event"], binding["tools"], binding["managed"]) == (
        "PreToolUse",
        ["Bash", "mcp__.*"],
        True,
    )

    # Hook в worktree задачи отчитывается там, где читает `harness health`.
    author = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
    git(repo, *author, "commit", "--allow-empty", "-m", "init")
    worktree = tmp_path / "issue-worktree"
    git(repo, "worktree", "add", "-b", "feature/issue-1-x", str(worktree))
    shutil.copytree(repo / HOOKS_DIR, worktree / HOOKS_DIR)
    assert run_hook(worktree, "codex", "git switch -c secret-branch") == 2

    after = describe(repo, hook)
    observed = after["last_observation"]
    assert {**observed, "observed_at": ""} == {
        "observed_at": "",
        "profile": "standard",
        "decision": "block",
        "reason_code": "branch-name",
        "body_executed": True,
        "event": "PreToolUse",
        "tool": "Bash",
        "runtime": "codex",
        "stale": False,
    }
    assert "secret-branch" not in json.dumps(after)

    # Пробный запуск отвечает за каждого ИИ и в журнал проекта не попадает.
    activity = check(repo, "hooks.activity")
    assert activity == check(repo, "hooks.activity") and activity["status"] == "ok"
    names = ", ".join(ai.runtime for ai in runtimes())
    for part in (
        f"hooks отвечают: {names} (",
        "остановлено 1, с вопросом",
        "branch-name 1",
        "последний запуск: codex 2",
    ):
        assert part in activity["message"]
    rule = repo / HOOKS_DIR / "git_rules.py"
    source = rule.read_bytes()
    rule.write_text("raise RuntimeError\n", encoding="utf-8")
    broken = check(repo, "hooks.activity")
    assert broken["status"] == "fail"
    assert "codex («git status» остановлена" in broken["message"]
    # Изменённый файл обычный update оставил бы как есть.
    *_, option, path = shlex.split(broken["fix"]["command"])
    assert (option, path) == ("--force-seed-file", f"{HOOKS_DIR}/git_rules.py")
    assert harness("update", str(repo), option, path).returncode == 0
    assert rule.read_bytes() == source

    # Наблюдение говорит о подключении, которого больше нет.
    save(repo, CODEX, {"hooks": {}})
    unwired_now = describe(repo, hook)
    assert unwired_now["runtimes"]["codex"]["bindings"] == []
    assert unwired_now["runtimes"]["claude"]["bindings"]
    assert unwired_now["last_observation"]["stale"] is True


def test_the_profile_names_its_source_and_escalations(repo: Path) -> None:
    set_policy(repo, None)
    updated = harness("update", str(repo))
    assert updated.returncode == 0, updated.stderr
    result = check(repo)
    assert result["status"] == "ok"
    assert "профиль standard (по умолчанию)" in result["message"]

    strict = {"profile": "strict", "roles": ["developer"]}
    set_policy(repo, {"profile": "standard", "escalations": [strict]})
    message = check(repo)["message"]
    assert "профиль strict (.harness/project.json; базовый standard)" in message
    assert "эскалации: strict: roles=developer" in message

    set_policy(repo, {"profile": "lenient"})
    result = check(repo)
    assert result["status"] == "fail"
    assert "применяют strict" in result["message"]


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("guard.sh", "fail"),
        ("guard.py", "fail"),
        ("guard_rules.py", "fail"),
        ("adapters/codex.py", "fail"),
        ("git_rules.py", "fail"),
        ("skill_usage.py", "warn"),
        ("record-qa-gate-pass.sh", "warn"),
    ],
)
def test_a_missing_hook_file_is_named_and_update_restores_it(
    repo: Path, name: str, status: str
) -> None:
    (repo / HOOKS_DIR / name).unlink()

    result = check(repo)

    assert result["status"] == status
    assert result["message"].count(f"{HOOKS_DIR}/{name}: файл отсутствует") == 1
    assert result["fix"]["command"].endswith(f"update {repo}")
    assert harness("update", str(repo)).returncode == 0
    assert check(repo)["status"] == "ok"


@pytest.mark.skipif(os.name == "nt", reason="the executable bit is a POSIX notion")
@pytest.mark.parametrize("name", ["guard.sh", "test-author-guard.py", "pre-push"])
def test_a_non_executable_entry_script_fails(repo: Path, name: str) -> None:
    script = repo / HOOKS_DIR / name
    script.chmod(script.stat().st_mode & ~0o111)

    result = check(repo)

    assert result["status"] == "fail"
    assert f"{name}: нет бита исполнения" in result["message"]


@pytest.mark.parametrize("path", [None, ".claude/hooks", "/no/such/.claude/hooks"])
def test_git_hooks_that_git_would_not_run_fail(repo: Path, path: str | None) -> None:
    document = load(repo, SETTINGS)
    if path is None:
        del document["env"]
    else:
        document["env"]["GIT_CONFIG_VALUE_1"] = path
    save(repo, SETTINGS, document)

    result = check(repo)

    assert result["status"] == "fail"
    assert "Git-hooks не подключены" in result["message"]


def test_an_action_that_the_settings_hide_from_the_hooks_fails(repo: Path) -> None:
    for adapter in runtimes():
        document = load(repo, adapter.config)
        native = adapter.events["PreToolUse"]
        [group] = document[adapter.hooks_key][native]
        lost, *kept = [tool.native for tool in adapter.tools]
        group["matcher"] = f"^({'|'.join(kept)})$"
        save(repo, adapter.config, document)

        result = check(repo)

        assert result["status"] == "fail", adapter.runtime
        assert (
            f"{adapter.config}: {native} ({lost}) не подключён к guard.sh, не работают "
            "критические hooks: protect-hook-policy, block-dangerous-git"
        ) in result["message"]
        assert (
            f"дрейф: конфликтов managed hooks 1 ({adapter.runtime})"
            in (result["message"])
        )
        assert result["fix"] is not None


def test_a_setting_that_turns_the_hooks_off_fails(repo: Path) -> None:
    for adapter in runtimes():
        for switch in adapter.switches:
            path = repo / switch.file.replace("*", "")
            before = path.read_bytes() if path.exists() else None
            if path.suffix == ".toml":
                *tables, key = switch.keys
                text = f"[{'.'.join(tables)}]\n{key} = {json.dumps(switch.value)}\n"
                path.write_text(text, encoding="utf-8")
            else:
                document = json.loads(before) if before else {}
                *outer, key = switch.keys
                inner = document
                for name in outer:
                    inner = inner.setdefault(name, {})
                inner[key] = switch.value
                path.write_text(json.dumps(document), encoding="utf-8")

            result = check(repo)

            assert result["status"] == "fail"
            named = f"{path.relative_to(repo).as_posix()}: настройка {'.'.join(switch.keys)}"
            assert f"{named} = {json.dumps(switch.value)}" in result["message"]
            assert "уберите" in result["fix"]["text"]
            path.unlink() if before is None else path.write_bytes(before)
    (repo / ".codex/config.toml").write_text("[features\n", encoding="utf-8")
    result = check(repo)
    assert result["status"] == "warn"
    assert ".codex/config.toml не читается" in result["message"]


def test_a_removed_entry_or_settings_file_is_named(repo: Path) -> None:
    document = load(repo, SETTINGS)
    del document["hooks"]["PostToolUse"], document["hooks"]["Stop"]
    save(repo, SETTINGS, document)
    message = check(repo)["message"]
    assert (
        f"{SETTINGS}: PostToolUse (Bash, PowerShell, Monitor, Write, Edit, MultiEdit, "
        "NotebookEdit) не подключён к guard.sh"
    ) in message
    assert "не работают критические hooks: protect-hook-policy" in message
    assert f"{SETTINGS}: Stop не подключён к guard.sh, не работают hooks:" in message
    assert "добавить 2, заменить 0, убрать 0 (claude)" in message

    (repo / CODEX).unlink()
    assert f"{CODEX} отсутствует" in check(repo)["message"]
    (repo / SETTINGS).unlink()
    result = check(repo)
    assert result["status"] == "fail"
    assert (
        f"{SETTINGS} отсутствует: критические hooks не подключены"
        in (result["message"])
    )


def test_a_changed_hook_file_or_entry_is_drift(repo: Path) -> None:
    script = repo / HOOKS_DIR / "skill_usage.py"
    script.write_text(script.read_text(encoding="utf-8") + "\n# local\n", "utf-8")
    document = load(repo, SETTINGS)
    document["hooks"]["PreToolUse"][0]["hooks"][0]["timeout"] = 5
    save(repo, SETTINGS, document)

    result = check(repo)

    assert result["status"] == "warn"
    message = result["message"]
    assert f"дрейф: {HOOKS_DIR}/skill_usage.py отличается от шаблона" in message
    assert f"--force-seed-file {HOOKS_DIR}/skill_usage.py" in message
    assert "дрейф: конфликтов managed hooks 1 (claude)" in message
    # Изменённая запись всё ещё подключает hooks.
    assert "claude: критических hooks подключено 12/12" in message
    assert ".harness/.sandboxes/seed-backups/" in result["fix"]["text"]


def test_the_guard_of_the_test_author_is_wired_in_its_agent(repo: Path) -> None:
    hook = "test-author-guard"
    [binding] = describe(repo, hook)["runtimes"]["claude"]["bindings"]
    assert {"Bash", "Write", "Edit"} <= set(binding["tools"])

    agent = repo / ".claude/agents/test-author.md"
    text = agent.read_text(encoding="utf-8")
    agent.write_text(text.replace("test-author-guard.py", "x.py"), encoding="utf-8")
    result = check(repo)
    assert result["status"] == "fail"
    assert f"не подключён критический hook {hook}" in result["message"]

    # Без самого агента его hook не нужен.
    agent.unlink()
    (repo / HOOKS_DIR / "test-author-guard.py").unlink()
    assert hook not in standalone(repo)


def test_check_is_skipped_without_the_hooks_capabilities(tmp_path: Path) -> None:
    git(tmp_path, "init", "-b", "main")
    assert harness("init", str(tmp_path)).returncode == 0

    assert check(tmp_path)["status"] == "skipped"


def test_the_policy_file_follows_the_project_file(repo: Path) -> None:
    path = repo / POLICY_FILE
    installed = path.read_bytes()
    # Другой конец строки после клона — не дрейф.
    path.write_bytes(installed.replace(b"\n", b"\r\n"))
    assert POLICY_FILE not in check(repo)["message"]

    path.write_text("{not json", encoding="utf-8")
    assert POLICY_DRIFT in check(repo)["message"]
    path.write_bytes(installed)
    document = load(repo, POLICY_FILE)
    document["hook_versions"][f"{HOOKS_DIR}/guard.py"] = "0" * 64
    save(repo, POLICY_FILE, document)
    assert POLICY_DRIFT in check(repo)["message"]

    path.unlink()
    result = check(repo)
    assert result["status"] == "warn"
    assert f"{POLICY_FILE} отсутствует" in result["message"]
    assert "update" in result["fix"]["command"]
    assert f"{POLICY_FILE} отсутствует" in standalone(repo)

    set_policy(repo, {"profile": "strict"})
    assert harness("update", str(repo)).returncode == 0
    assert POLICY_FILE not in check(repo)["message"]


# A lone surrogate passes hook_policy_problems and JSON, but has no UTF-8 form: the resolver
# refuses it (PolicyError), and the hooks keep the configured profile.
UNENCODABLE_POLICY: JsonObject = {
    "profile": "minimal",
    "escalations": [{"profile": "standard", "paths": ["a\ud800b"]}],
}
UNENCODABLE_PROBLEM = (
    ".harness/project.json hook_policy text cannot be encoded as UTF-8: "
    "surrogates not allowed"
)


@pytest.mark.parametrize("policy_file", ["kept", "removed"])
def test_a_hook_policy_without_a_utf8_form_fails_with_the_resolver_problem(
    repo: Path, policy_file: str
) -> None:
    set_policy(repo, UNENCODABLE_POLICY)
    if policy_file == "removed":
        (repo / POLICY_FILE).unlink()

    result = check(repo)

    message = result["message"]
    assert result["status"] == "fail"
    assert UNENCODABLE_PROBLEM in message
    assert "применяют strict" not in message
    assert "профиль standard (.harness/project.json; базовый minimal)" in message
    assert "эскалации: standard: paths=a\\ud800b" in message
    standalone(repo).encode("utf-8")


def test_console_route_of_the_policy_warn_does_not_promise_that_update_fixes_it() -> (
    None
):
    from harness.console.tui.shell import check_route

    route = check_route("hooks.policy")

    # The warn stays after `harness update` (the second runtime lacks some hooks), so the console
    # neither calls it a wiring error nor sends the user to Update Harness.
    assert route.section == "Diagnostics"
    assert "неверно" not in route.title
    assert route.title != check_route("environment.hook_bash").title
    assert check_route("hooks.policy", "en").title != route.title
