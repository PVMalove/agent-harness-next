"""`harness init|adopt|update` ведут записи hooks в файле настроек каждого ИИ, не трогая чужие."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from harness.health.hook_catalog import (
    HOOKS_DIR,
    RETIRED_HOOKS,
    runtimes,
    settings_bytes,
)
from harness.health.hook_settings import entry_digest
from harness.json_types import JsonObject
from tests.core.test_uninstall import copy_installed_repo, git, harness

SETTINGS = ".claude/settings.local.json"
INTEGRATIONS = ".harness/integrations.json"
LOCK = ".harness/harness.lock"
BACKUPS = ".harness/.sandboxes/seed-backups"
USER_HOOK = {"type": "command", "command": "bash scripts/own-check.sh"}

# Файл ИИ, раздел hooks и записи harness: событие ИИ -> (инструменты, событие правил). Имена взяты
# из документации ИИ и записаны заново: по ним видно адаптер, который перестал понимать свой ИИ.
SHELL = "Bash|PowerShell|Monitor"
FILES = "Write|Edit|MultiEdit|NotebookEdit"
READS = "Read|Grep"
WEB = "WebFetch|WebSearch"
ENTRIES: dict[str, tuple[str, str, dict[str, tuple[str, str]]]] = {
    "claude": (
        SETTINGS,
        "hooks",
        {
            "PreToolUse": (
                f"^({SHELL}|{FILES}|{READS}|{WEB}|EnterWorktree|Skill|mcp__.*)$",
                "PreToolUse",
            ),
            "PostToolUse": (f"^({SHELL}|{FILES})$", "PostToolUse"),
            "Stop": ("", "Stop"),
            "SubagentStop": ("", "SubagentStop"),
            "SessionStart": ("", "SessionStart"),
            "UserPromptSubmit": ("", "UserPromptSubmit"),
            "SubagentStart": ("", "SubagentStart"),
            "PreCompact": ("", "PreCompact"),
        },
    ),
    "codex": (
        ".codex/hooks.json",
        "hooks",
        {
            "PreToolUse": ("^(Bash|apply_patch|Write|Edit|mcp__.*)$", "PreToolUse"),
            "PostToolUse": ("^(Bash|apply_patch|Write|Edit)$", "PostToolUse"),
            "Stop": ("", "Stop"),
            "SubagentStop": ("", "SubagentStop"),
            "SessionStart": ("", "SessionStart"),
            "UserPromptSubmit": ("", "UserPromptSubmit"),
            "SubagentStart": ("", "SubagentStart"),
        },
    ),
    "gemini": (
        ".gemini/settings.json",
        "hooks",
        {
            "BeforeTool": (
                "^(run_shell_command|write_file|replace|read_file|read_many_files|grep_search"
                "|search_file_content|web_fetch|google_web_search|activate_skill|mcp_.*)$",
                "PreToolUse",
            ),
            "AfterTool": ("^(run_shell_command|write_file|replace)$", "PostToolUse"),
            "AfterAgent": ("", "Stop"),
            "SessionStart": ("", "SessionStart"),
            "BeforeAgent": ("", "UserPromptSubmit"),
        },
    ),
    "antigravity": (
        ".agents/hooks.json",
        "agent-harness-guards",
        {
            "PreToolUse": (
                "^(run_command|write_file|edit_file|read_file|search_web|call_mcp_tool|mcp_.*)$",
                "PreToolUse",
            ),
            "PostToolUse": ("^(run_command|write_file|edit_file)$", "PostToolUse"),
            "Stop": ("", "Stop"),
            "SessionStart": ("", "SessionStart"),
            "PreInvocation": ("", "UserPromptSubmit"),
        },
    ),
    "cursor": (
        ".cursor/hooks.json",
        "hooks",
        {
            # Полного списка инструментов приложение не публикует: hook получает каждый.
            "preToolUse": ("", "PreToolUse"),
            "postToolUse": (
                "^(Shell|Write|StrReplace|Edit|EditNotebook)$",
                "PostToolUse",
            ),
            "stop": ("", "Stop"),
            "subagentStop": ("", "SubagentStop"),
            "sessionStart": ("", "SessionStart"),
        },
    ),
    "grok": (
        ".grok/hooks/agent-harness.json",
        "hooks",
        {
            "PreToolUse": (
                "^(run_terminal_command|monitor|write|search_replace|hashline_edit"
                "|apply_patch|read_file|hashline_read|grep|hashline_grep|web_fetch"
                "|web_search|skill|Shell|Write|StrReplace|Edit|EditNotebook|Delete|Read"
                "|Grep|WebFetch|WebSearch|MCP:.*|.+__.+)$",
                "PreToolUse",
            ),
            "PostToolUse": (
                "^(run_terminal_command|monitor|write|search_replace|hashline_edit"
                "|apply_patch|Shell|Write|StrReplace|Edit|EditNotebook)$",
                "PostToolUse",
            ),
            "Stop": ("", "Stop"),
            "SubagentStop": ("", "SubagentStop"),
            "SessionStart": ("", "SessionStart"),
            "SubagentStart": ("", "SubagentStart"),
        },
    ),
}
CRITICAL = {**dict.fromkeys(ENTRIES, 11), "claude": 12}
# Срок hook-а в единицах ИИ и поле, по которому он запрещает действие, если hook не
# запустился.
TIMEOUTS = {**dict.fromkeys(ENTRIES, 60), "gemini": 60000, "antigravity": 30}
FAILS_CLOSED = {
    "claude": {"onFailure": "block"},
    "codex": {"onFailure": "block"},
    "cursor": {"failClosed": True},
    "grok": {"failClosed": True},
}
# Ещё столько они ждут hook worker-а, пока человек отвечает на его вопрос в Console.
PATIENCE = {"claude": 300, "codex": 300, "grok": 300}


@pytest.fixture(scope="module")
def _installed_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("hook-settings-template") / "project"
    root.mkdir()
    git(root, "init", "-b", "main")
    result = harness("init", str(root), "--capability", "engineering-suite")
    assert result.returncode == 0, result.stderr
    return root


@pytest.fixture
def repo(tmp_path: Path, _installed_template: Path) -> Path:
    return copy_installed_repo(_installed_template, tmp_path / "project")


def update(repo: Path, *flags: str) -> str:
    result = harness("update", str(repo), *flags)
    assert result.returncode == 0, result.stderr
    return result.stdout


def load(repo: Path, path: str) -> JsonObject:
    document: JsonObject = json.loads((repo / path).read_text(encoding="utf-8"))
    return document


def save(repo: Path, path: str, document: JsonObject) -> None:
    (repo / path).parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2) + "\n"
    (repo / path).write_text(text, encoding="utf-8")


def handlers(repo: Path, runtime: str) -> Iterator[tuple[str, str, JsonObject]]:
    """(событие, matcher, запись) из файла ИИ; событие без инструмента пишется и без группы."""
    path, key, _ = ENTRIES[runtime]
    for event, groups in load(repo, path)[key].items():
        for group in groups:
            for handler in group.get("hooks", [group]):
                yield event, group.get("matcher", ""), handler


def wiring(repo: Path, runtime: str) -> dict[str, tuple[str, str]]:
    """Записи harness: событие -> (инструменты, событие правил)."""
    found = {}
    for event, matcher, handler in handlers(repo, runtime):
        _, called, arguments = handler["command"].partition("guard.sh")
        if called:
            named, rule_event = re.findall(r"\w+", arguments)[:2]
            assert named == ("claude" if runtime == "grok" else runtime)
            assert event not in found, "у события одна запись harness"
            found[event] = (matcher, rule_event)
    return found


def recorded(repo: Path, runtime: str) -> list[str]:
    adapter = next(item for item in runtimes() if item.runtime == runtime)
    [entry] = [
        item
        for item in load(repo, INTEGRATIONS)["integrations"]
        if item["id"] == adapter.integration_id
    ]
    assert (entry["kind"], entry["runtimes"]) == ("hook", [runtime])
    entries: list[str] = entry["managed_entries"]
    return entries


def test_every_ai_gets_its_own_settings(repo: Path) -> None:
    assert {adapter.runtime for adapter in runtimes()} == set(ENTRIES)
    for runtime, (_, _, expected) in ENTRIES.items():
        assert wiring(repo, runtime) == expected, runtime
        for event, _, handler in handlers(repo, runtime):
            blocking = event in ("PreToolUse", "BeforeTool", "preToolUse")
            patience = PATIENCE.get(runtime, 0) if blocking else 0
            assert handler["timeout"] == TIMEOUTS[runtime] + patience, event
            keys = handler.keys() & {"failClosed", "onFailure"}
            closed = FAILS_CLOSED.get(runtime, {}) if blocking else {}
            assert {key: handler[key] for key in keys} == closed, event
        assert recorded(repo, runtime) == sorted(
            entry_digest(*triple) for triple in handlers(repo, runtime)
        )
    # `grok` читает и настройки Claude Code: одинаковую команду из двух файлов он запускает один
    # раз.
    claude, grok = (
        {event: handler["command"] for event, _, handler in handlers(repo, ai)}
        for ai in ("claude", "grok")
    )
    assert grok.items() <= claude.items()


@pytest.mark.parametrize("command", ["init", "adopt"])
def test_install_keeps_the_settings_of_the_project(
    tmp_path: Path, command: str
) -> None:
    git(tmp_path, "init", "-b", "main")
    group = {"matcher": "x", "hooks": [USER_HOOK]}
    for path, key, _ in ENTRIES.values():
        own = {"own": {"keep": True}, key: {"Notification": [group]}}
        save(tmp_path, path, own)

    result = harness(command, str(tmp_path), "--capability", "engineering-suite")

    assert result.returncode == 0, result.stderr
    for runtime, (path, key, expected) in ENTRIES.items():
        assert wiring(tmp_path, runtime) == expected, runtime
        document = load(tmp_path, path)
        assert document["own"] == {"keep": True}
        # Файл без версии формата приложение Cursor не читает.
        assert document.get("version") == (1 if runtime == "cursor" else None)
        assert document[key]["Notification"] == [group]


def test_update_restores_removed_and_replaces_outdated_entries(repo: Path) -> None:
    for runtime, (path, key, _) in ENTRIES.items():
        document = load(repo, path)
        first, *others = document[key]
        # Первая запись устарела (harness когда-то писал её такой), остальные удалены, а рядом
        # лежит hook проекта. У приложения Cursor запись лежит прямо в событии, без группы.
        group = document[key][first][0]
        entries = group.get("hooks", document[key][first])
        entries[0]["command"] += " --old"
        digest = entry_digest(first, group.get("matcher", ""), entries[0])
        entries.append(USER_HOOK)
        for event in others:
            del document[key][event]
        save(repo, path, document)
        inventory = load(repo, INTEGRATIONS)
        for item in inventory["integrations"]:
            if item["config"] == path:
                item["managed_entries"] = sorted([*item["managed_entries"], digest])
        save(repo, INTEGRATIONS, inventory)

    report = update(repo)

    for runtime, (path, key, expected) in ENTRIES.items():
        assert wiring(repo, runtime) == expected, runtime
        commands = [handler["command"] for _, _, handler in handlers(repo, runtime)]
        assert commands.count(USER_HOOK["command"]) == 1
        assert not [command for command in commands if "--old" in command]
        assert (
            f"hooks merge: {path}: added={len(expected) - 1} replaced=1 current=0 "
            "retired=0 user=1 conflicts=0"
        ) in report
        total = CRITICAL[runtime]
        assert f"hooks check: {path}: critical wired {total}/{total}\n" in report

    # Повторное обновление не меняет ни одного файла.
    files = [*(path for path, _, _ in ENTRIES.values()), INTEGRATIONS]
    before = {path: (repo / path).read_bytes() for path in files}
    again = update(repo)
    assert {path: (repo / path).read_bytes() for path in files} == before
    assert again.count("added=0 replaced=0") == len(ENTRIES)


def test_an_entry_the_project_changed_is_a_conflict(repo: Path) -> None:
    changed = {}
    for runtime, (path, key, _) in ENTRIES.items():
        document = load(repo, path)
        event, (group,) = next(iter(document[key].items()))
        group["matcher"] = "x"
        changed[runtime] = event
        save(repo, path, document)
    before = {path: (repo / path).read_bytes() for path, _, _ in ENTRIES.values()}

    for _ in range(
        2
    ):  # Правка проекта не становится записью harness и со второго раза.
        report = update(repo)
        for runtime, (path, _, _) in ENTRIES.items():
            assert (repo / path).read_bytes() == before[path]
            assert f"hooks conflict: {path}: {changed[runtime]} [x] guard.sh" in report
            assert f"--force-seed-file {path}" in report
            assert f"hooks check: {path}: critical wired 0/{CRITICAL[runtime]}" in (
                report
            )

    paths = [path for path, _, _ in ENTRIES.values()]
    update(repo, *(flag for path in paths for flag in ("--force-seed-file", path)))
    for adapter in runtimes():
        assert (repo / adapter.config).read_bytes() == settings_bytes(adapter, repo)
        assert wiring(repo, adapter.runtime) == ENTRIES[adapter.runtime][2]


def test_an_unreadable_settings_file_is_left_unchanged(repo: Path) -> None:
    for path, _, _ in ENTRIES.values():
        (repo / path).write_text("{not json", encoding="utf-8")

    report = update(repo)

    for path, _, _ in ENTRIES.values():
        assert (repo / path).read_text(encoding="utf-8") == "{not json"
        assert f"hooks merge: {path}: cannot merge: " in report


def test_update_moves_a_project_to_the_single_entry_point(repo: Path) -> None:
    """Прежняя раскладка: по скрипту на правило и по записи на скрипт."""
    old = {f"{HOOKS_DIR}/{name}": f"# {name}\n".encode() for name in RETIRED_HOOKS}
    lock = load(repo, LOCK)
    for name, content in old.items():
        (repo / name).write_bytes(content)
        lock["seed_files"][name] = None
    # Модуль, который проект изменил под прежние скрипты: новое ядро с ним не работает.
    parser = f"{HOOKS_DIR}/shell_parser.py"
    (repo / parser).write_bytes(b"# local\n")
    save(repo, LOCK, lock)
    for path, key, _ in ENTRIES.values():
        document = load(repo, path)
        entry = {"command": f'bash "{HOOKS_DIR}/block-pr-merge.sh"', "timeout": 5}
        event, (first,) = next(iter(document[key].items()))
        group = {"matcher": "Bash", "hooks": [entry, USER_HOOK]}
        document[key] = {
            event: [group] if "hooks" in first else group["hooks"],
            "Notification": [{"hooks": [entry]}],
        }
        save(repo, path, document)

    report = update(repo)

    for runtime, (path, key, expected) in ENTRIES.items():
        assert wiring(repo, runtime) == expected, runtime
        commands = [handler["command"] for _, _, handler in handlers(repo, runtime)]
        assert len(commands) == len(expected) + 1 and USER_HOOK["command"] in commands
        assert "Notification" not in load(repo, path)[key]
        assert f"{path}: added={len(expected)} replaced=0 current=0 retired=2" in report
    [backup] = (repo / BACKUPS).iterdir()
    for name, content in old.items():
        assert not (repo / name).exists()
        assert (backup / name).read_bytes() == content
    assert (backup / parser).read_bytes() == b"# local\n"
    assert (repo / parser).stat().st_size > 1000
    assert not RETIRED_HOOKS & {
        Path(name).name for name in load(repo, LOCK)["seed_files"]
    }
    assert "Перезапустите открытые сессии ИИ" in report
    assert "Перезапустите открытые сессии ИИ" not in update(repo)


def _git_env(*settings: tuple[str, str]) -> dict[str, str]:
    env = {"GIT_CONFIG_COUNT": str(len(settings))}
    for index, (key, value) in enumerate(settings):
        env |= {f"GIT_CONFIG_KEY_{index}": key, f"GIT_CONFIG_VALUE_{index}": value}
    return env


def test_update_merges_the_git_env_with_the_settings_of_the_project(repo: Path) -> None:
    """The absolute `core.hooksPath` of the harness is the last one; the user's settings stay."""
    gc = ("gc.auto", "0")
    ours = ("core.hooksPath", (repo.resolve() / HOOKS_DIR).as_posix())
    husky = ("core.hooksPath", ".husky")
    damaged = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "core.pager"}
    assert load(repo, SETTINGS)["env"] == _git_env(gc, ours)
    for before, after in (
        ({}, _git_env(gc, ours)),
        (_git_env(gc), _git_env(gc, ours)),
        (_git_env(gc, ("core.hooksPath", ".claude/hooks")), _git_env(gc, ours)),
        (_git_env(gc, ("core.hooksPath", "/old/.claude/hooks")), _git_env(gc, ours)),
        (_git_env(("gc.auto", "1"), husky), _git_env(("gc.auto", "1"), husky, ours)),
        (damaged, damaged),
    ):
        document = load(repo, SETTINGS)
        document["env"] = {"EDITOR": "vim", **before}
        save(repo, SETTINGS, document)

        report = update(repo)

        assert load(repo, SETTINGS)["env"] == {"EDITOR": "vim", **after}
        assert ("GIT_CONFIG_* в env повреждён" in report) == (before is damaged)


def test_update_of_a_legacy_project_leaves_project_json_without_hook_policy(
    repo: Path,
) -> None:
    data = load(repo, ".harness/project.json")
    del data["hook_policy"]
    save(repo, ".harness/project.json", data)
    legacy = (repo / ".harness/project.json").read_bytes()

    update(repo)

    assert (repo / ".harness/project.json").read_bytes() == legacy
