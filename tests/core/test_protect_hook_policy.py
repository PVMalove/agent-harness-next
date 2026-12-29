"""Критичный guard protect-hook-policy (issue #794): правки политики hooks файлами и командами."""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

from harness.orchestration.hook_policy import parse_hook_response

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"
BASH = shutil.which("bash")
POLICY = {"profile": "strict", "escalations": [{"roles": ["qa"], "profile": "strict"}]}


def _load(filename: str = "protect_hook_policy.py") -> ModuleType:
    """Import a hook the way the installed copy imports itself (siblings on sys.path)."""
    sys.path.insert(0, str(HOOKS))
    try:
        spec = importlib.util.spec_from_file_location(
            f"{filename[:-3]}_unit", HOOKS / filename
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(HOOKS))


guard = _load()


@pytest.fixture
def project(tmp_path: Path) -> Path:
    config = tmp_path / ".harness" / "project.json"
    config.parent.mkdir()
    config.write_text(
        json.dumps(
            {"qa_gate_commands": ["make lint"], "hook_policy": POLICY}, indent=2
        ),
        encoding="utf-8",
    )
    (tmp_path / ".claude" / "hooks").mkdir(parents=True)
    (tmp_path / ".claude" / "settings.local.json").write_text("{}", encoding="utf-8")
    return tmp_path


def _verdict(
    root: Path, tool: str, tool_input: dict[str, object], cwd: Path | None = None
) -> str | None:
    """None — разрешено, иначе reason_code отказа."""
    payload = {"tool_name": tool, "tool_input": tool_input, "cwd": str(cwd or root)}
    try:
        guard.decide(payload, str(root))
    except guard.Refusal as refusal:
        return str(refusal.code)
    return None


def _write(root: Path, path: str | Path, content: str) -> str | None:
    return _verdict(root, "Write", {"file_path": str(path), "content": content})


def _edit(
    root: Path, path: str | Path, old: str, new: str, **extra: object
) -> str | None:
    return _verdict(
        root,
        "Edit",
        {"file_path": str(path), "old_string": old, "new_string": new, **extra},
    )


def _bash(root: Path, command: str, cwd: Path | None = None) -> str | None:
    return _verdict(root, "Bash", {"command": command}, cwd)


# -- Write/Edit of .harness/project.json: the hook_policy key is compared, not the file ----------


def test_an_edit_of_another_key_is_allowed(project: Path) -> None:
    config = project / ".harness" / "project.json"

    assert _edit(project, config, '"make lint"', '"make test"') is None
    document = {"qa_gate_commands": [], "hook_policy": POLICY, "language": "ru"}
    assert _write(project, config, json.dumps(document)) is None


def test_a_rewrite_that_keeps_the_parsed_policy_is_allowed(project: Path) -> None:
    config = project / ".harness" / "project.json"
    reordered = {
        "hook_policy": {"escalations": POLICY["escalations"], "profile": "strict"}
    }

    assert _write(project, config, json.dumps(reordered, indent=8)) is None


@pytest.mark.parametrize(
    "changed",
    [
        {"profile": "minimal"},
        {"profile": "strict"},
        {"profile": "strict", "escalations": []},
        None,
    ],
)
def test_a_changed_or_removed_policy_is_blocked(project: Path, changed: object) -> None:
    config = project / ".harness" / "project.json"
    document: dict[str, object] = {"qa_gate_commands": []}
    if changed is not None:
        document["hook_policy"] = changed

    assert _write(project, config, json.dumps(document)) == "hook-policy-changed"


def test_an_edit_that_changes_the_policy_is_blocked(project: Path) -> None:
    config = project / ".harness" / "project.json"

    assert (
        _edit(
            project,
            config,
            '"profile": "strict"',
            '"profile": "minimal"',
            replace_all=True,
        )
        == "hook-policy-changed"
    )
    edits = [
        {"old_string": '"make lint"', "new_string": '"make all"'},
        {"old_string": '"profile": "strict",', "new_string": '"profile": "standard",'},
    ]
    assert (
        _verdict(project, "MultiEdit", {"file_path": str(config), "edits": edits})
        == "hook-policy-changed"
    )
    assert (
        _verdict(project, "MultiEdit", {"file_path": str(config), "edits": edits[:1]})
        is None
    )


def test_a_policy_added_to_a_project_without_one_is_blocked(project: Path) -> None:
    config = project / ".harness" / "project.json"
    config.write_text(json.dumps({"qa_gate_commands": []}), encoding="utf-8")

    assert _write(project, config, json.dumps({"qa_gate_commands": ["x"]})) is None
    assert (
        _write(project, config, json.dumps({"hook_policy": {"profile": "standard"}}))
        == "hook-policy-changed"
    )


def test_creating_the_file_is_allowed_only_without_a_policy(project: Path) -> None:
    fresh = project / "other" / ".harness" / "project.json"

    assert _write(project, fresh, json.dumps({"language": "ru"})) is None
    assert (
        _write(project, fresh, json.dumps({"hook_policy": POLICY}))
        == "hook-policy-changed"
    )
    assert _edit(project, fresh, "", '{"language": "ru"}') is None


@pytest.mark.parametrize(
    "content",
    ["{not json", "[]", '"text"', '{"hook_policy": {}, "hook_policy": {}}', ""],
)
def test_an_unparseable_result_is_blocked(project: Path, content: str) -> None:
    config = project / ".harness" / "project.json"

    assert _write(project, config, content) == "hook-policy-unparseable"


def test_an_unparseable_file_before_the_edit_is_blocked(project: Path) -> None:
    config = project / ".harness" / "project.json"
    config.write_text("{broken", encoding="utf-8")

    assert _edit(project, config, "broken", '"x": 1}') == "hook-policy-unparseable"
    assert _write(project, config, "{}") == "hook-policy-unparseable"
    config.write_bytes(b'{"a": "\xff"}')
    assert _write(project, config, "{}") == "hook-policy-unparseable"


@pytest.mark.parametrize(
    "tool_input",
    [
        {"old_string": "absent", "new_string": "x"},
        {"old_string": ",", "new_string": ";"},
        {"old_string": 1, "new_string": "x"},
        {"old_string": "", "new_string": "x"},
    ],
)
def test_an_edit_whose_result_cannot_be_computed_is_blocked(
    project: Path, tool_input: dict[str, object]
) -> None:
    config = project / ".harness" / "project.json"

    assert (
        _verdict(project, "Edit", {"file_path": str(config), **tool_input})
        == "hook-policy-unparseable"
    )
    assert (
        _verdict(project, "MultiEdit", {"file_path": str(config), "edits": []})
        == "hook-policy-unparseable"
    )
    assert (
        _verdict(project, "NotebookEdit", {"notebook_path": str(config)})
        == "hook-policy-unparseable"
    )
    assert (
        _verdict(project, "Write", {"file_path": str(config), "content": 5})
        == "hook-policy-unparseable"
    )


# -- Settings, .codex/hooks.json and the hook directories ----------------------------------------


@pytest.mark.parametrize(
    "relative",
    [
        ".claude/settings.json",
        ".claude/settings.local.json",
        ".claude/settings.team.json",
        ".codex/hooks.json",
        ".claude/hooks/block-pr-merge.sh",
        ".claude/hooks/sub/new-hook.sh",
        ".codex/hooks/guard.py",
        ".CLAUDE/Settings.JSON",
    ],
)
@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit", "NotebookEdit"])
def test_an_agent_cannot_edit_the_hook_configuration(
    project: Path, relative: str, tool: str
) -> None:
    field = "notebook_path" if tool == "NotebookEdit" else "file_path"
    target = project / relative

    assert (
        _verdict(project, tool, {field: str(target), "content": "{}"})
        == "agent-config-edit"
    )


@pytest.mark.parametrize(
    "relative",
    [
        "src/app.py",
        ".claude/settings.txt",
        ".claude/agents/test-author.md",
        "settings.json",
        "notes/policy.md",
        "harness/project/hooks/block-pr-merge.sh",
        ".harness/project.json.bak",
    ],
)
def test_other_files_are_not_protected(project: Path, relative: str) -> None:
    assert _write(project, project / relative, "x") is None


def test_a_relative_path_is_resolved_against_the_payload_cwd(project: Path) -> None:
    assert (
        _verdict(
            project,
            "Write",
            {"file_path": "settings.json", "content": "{}"},
            project / ".claude",
        )
        == "agent-config-edit"
    )
    assert (
        _verdict(
            project,
            "Write",
            {"file_path": "../.claude/hooks/x.sh", "content": ""},
            project / "src",
        )
        == "agent-config-edit"
    )
    assert (
        _verdict(
            project, "Write", {"file_path": "settings.json", "content": "{}"}, project
        )
        is None
    )


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available")


def test_a_symlink_to_a_protected_path_changes_nothing(project: Path) -> None:
    _link(project / "alias.json", project / ".harness" / "project.json")
    _link(project / "cfg.json", project / ".claude" / "settings.local.json")
    _link(project / "hookdir", project / ".claude" / "hooks")
    _link(project / "meta", project / ".harness")

    assert (
        _write(
            project,
            project / "alias.json",
            json.dumps({"hook_policy": {"profile": "minimal"}}),
        )
        == "hook-policy-changed"
    )
    assert (
        _write(project, project / "alias.json", json.dumps({"hook_policy": POLICY}))
        is None
    )
    assert _write(project, project / "cfg.json", "{}") == "agent-config-edit"
    assert _write(project, project / "hookdir" / "x.sh", "") == "agent-config-edit"
    assert (
        _write(project, project / "meta" / "project.json", "{}")
        == "hook-policy-changed"
    )


def test_a_payload_without_a_path_or_a_command_is_blocked(project: Path) -> None:
    assert _verdict(project, "Write", {}) == "hook-policy-protected"
    assert _verdict(project, "Write", {"file_path": ""}) == "hook-policy-protected"
    payloads: list[object] = [None, [], {"tool_input": "x"}, {"cwd": "x"}]
    for payload in payloads:
        with pytest.raises(guard.Refusal):
            guard.decide(payload, str(project))


# -- Write/Edit of .harness/project.json: the quality_metrics.mutation key (issue #1636) ----------


MUTATION = {"mode": "blocking", "min_score": 0.8}


def _with_mutation(project: Path) -> Path:
    config = project / ".harness" / "project.json"
    document = {
        "language": "ru",
        "quality_metrics": {"mutation": MUTATION},
        "hook_policy": POLICY,
    }
    config.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return config


@pytest.mark.parametrize(
    "metrics",
    [
        {"mutation": {"mode": "off", "min_score": 0.8}},
        {"mutation": {"mode": "blocking"}},
        {"mutation": {**MUTATION, "waivers_path": "docs/waivers.json"}},
        {"mutation": None},
        {},
        [],
        None,
    ],
)
def test_a_changed_or_removed_mutation_policy_is_blocked(
    project: Path, metrics: object
) -> None:
    config = _with_mutation(project)
    document: dict[str, object] = {"language": "ru", "hook_policy": POLICY}
    if metrics is not None:
        document["quality_metrics"] = metrics

    assert _write(project, config, json.dumps(document)) == "hook-policy-protected"


def test_an_edit_that_weakens_the_mutation_policy_is_blocked_with_its_reason(
    project: Path,
) -> None:
    config = _with_mutation(project)
    payload = {
        "tool_name": "Edit",
        "tool_input": {
            "file_path": str(config),
            "old_string": '"min_score": 0.8',
            "new_string": '"min_score": 0.1',
        },
        "cwd": str(project),
    }

    with pytest.raises(guard.Refusal) as refused:
        guard.decide(payload, str(project))

    assert refused.value.code == "hook-policy-protected"
    assert refused.value.ask is False
    assert "quality_metrics.mutation" in refused.value.message


def test_a_mutation_policy_added_by_an_agent_is_blocked(project: Path) -> None:
    config = project / ".harness" / "project.json"
    document = {"quality_metrics": {"mutation": MUTATION}, "hook_policy": POLICY}

    assert _write(project, config, json.dumps(document)) == "hook-policy-protected"


def test_an_edit_that_keeps_the_mutation_policy_is_allowed(project: Path) -> None:
    config = _with_mutation(project)
    reordered = {
        "hook_policy": POLICY,
        "quality_metrics": {
            "mutation": {"min_score": 0.8, "mode": "blocking"},
            "other": 1,
        },
        "language": "en",
    }

    assert _edit(project, config, '"language": "ru"', '"language": "en"') is None
    assert _write(project, config, json.dumps(reordered)) is None


# -- .harness/mutation-waivers.json: only a person writes it (issue #1636) -------------------------

WAIVERS = ".harness/mutation-waivers.json"


def test_an_agent_cannot_create_or_edit_the_mutation_waivers(project: Path) -> None:
    waivers = project / WAIVERS

    created = _write(project, waivers, "[]")
    waivers.write_text('{"waivers": []}', encoding="utf-8")

    assert created == "hook-policy-protected"
    assert _write(project, waivers, "[]") == "hook-policy-protected"
    assert _edit(project, waivers, "[]", "[1]") == "hook-policy-protected"
    assert _write(project, WAIVERS.upper(), "[]") == "hook-policy-protected"


def test_a_symlink_to_the_mutation_waivers_changes_nothing(project: Path) -> None:
    waivers = project / WAIVERS
    waivers.write_text("[]", encoding="utf-8")
    _link(project / "alias.json", waivers)

    assert _write(project, "alias.json", "[]") == "hook-policy-protected"


def test_the_waivers_refusal_names_the_file_and_the_way_out(project: Path) -> None:
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": WAIVERS, "content": "[]"},
        "cwd": str(project),
    }

    with pytest.raises(guard.Refusal) as refused:
        guard.decide(payload, str(project))

    assert WAIVERS in refused.value.message
    assert "передай обоснование человеку" in refused.value.message
    assert refused.value.ask is False


def test_a_namesake_of_the_waivers_file_elsewhere_is_not_protected(
    project: Path,
) -> None:
    assert _write(project, "tests/fixtures/mutation-waivers.json", "[]") is None


def test_a_shell_patch_to_the_mutation_waivers_is_blocked(project: Path) -> None:
    patch = (
        "apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: .harness/mutation-waivers.json\n"
        "+[]\n*** End Patch\nEOF"
    )

    assert _bash(project, patch) == "hook-policy-protected"


# -- Bash: the result of a command is compared with the snapshot taken before it ----------------


def _shell(root: Path, event: str, call: str = "1") -> tuple[str, bool] | None:
    """None — allowed, otherwise the reason code and whether a person is asked."""
    payload = {
        "session_id": "s",
        "tool_use_id": call,
        "hook_event_name": event,
        "tool_name": "Bash",
        "tool_input": {"command": "python3 tool.py"},
        "cwd": str(root),
    }
    try:
        guard.decide(payload, str(root))
    except guard.Refusal as refusal:
        return refusal.code, refusal.ask
    return None


@pytest.mark.parametrize(
    ("file", "content"),
    [
        (".harness/project.json", '{"hook_policy": {"profile": "minimal"}}'),
        (WAIVERS, "[]"),
        (".claude/settings.local.json", '{"disableAllHooks": true}'),
        (".claude/hooks/block-pr-merge.sh", "exit 0"),
    ],
)
def test_a_command_that_changed_a_protected_value_stops_the_work_once(
    project: Path, file: str, content: str
) -> None:
    assert _shell(project, "PreToolUse") is None
    (project / file).write_text(content, encoding="utf-8")

    assert _shell(project, "PostToolUse") == ("hook-policy-changed", False)
    assert _shell(project, "PreToolUse", "2") == ("hook-policy-changed", True)
    assert _shell(project, "PreToolUse", "3") is None

    # A command that runs in parallel or fails has no answer of its own: the next one asks.
    (project / file).unlink()
    assert _shell(project, "PreToolUse", "4") == ("hook-policy-changed", True)
    assert _shell(project, "PreToolUse", "5") is None


def test_a_command_that_changed_no_protected_value_is_allowed(project: Path) -> None:
    assert _bash(project, f"grep x {WAIVERS} > .harness/project.json; $X") is None
    assert _shell(project, "PreToolUse") is None
    (project / ".harness/project.json").write_text(
        json.dumps({"hook_policy": POLICY, "language": "ru"}), encoding="utf-8"
    )
    (project / ".claude/settings.local.json").write_text(
        '{"permissions": {"allow": ["Bash(ls)"]}}', encoding="utf-8"
    )

    assert _shell(project, "PostToolUse") is None
    assert _shell(project, "PreToolUse", "2") is None


def test_the_decision_ignores_profile_role_and_environment(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = project / ".harness" / "project.json"
    outcomes = []
    for profile in ("minimal", "standard", "strict"):
        config.write_text(
            json.dumps({"hook_policy": {"profile": profile}}), encoding="utf-8"
        )
        for value in ("minimal", "standard", "strict", ""):
            monkeypatch.setenv("HOOK_PROFILE", value)
            outcomes.append(
                (
                    _edit(project, ".claude/settings.json", "a", "b"),
                    _edit(project, config, f'"{profile}"', '"other"'),
                )
            )

    assert set(outcomes) == {("agent-config-edit", "hook-policy-changed")}


# -- the installed hook: envelope, exit codes and reason codes ------------------------------------

needs_bash = pytest.mark.skipif(BASH is None, reason="the hooks are bash scripts")


def _installed(tmp_path: Path, policy: object | None = POLICY) -> Path:
    shutil.copytree(
        HOOKS,
        tmp_path / ".claude" / "hooks",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    config = tmp_path / ".harness" / "project.json"
    config.parent.mkdir()
    document: dict[str, object] = {"qa_gate_commands": []}
    if policy is not None:
        document["hook_policy"] = policy
    config.write_text(json.dumps(document), encoding="utf-8")
    return tmp_path


def _run(
    project: Path, payload: object, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    text = payload if isinstance(payload, str) else json.dumps(payload)
    return subprocess.run(
        [str(BASH), str(project / ".claude" / "hooks" / "protect-hook-policy.sh")],
        input=text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=project,
        check=False,
        timeout=30,
    )


@needs_bash
@pytest.mark.parametrize(
    "policy", [None, {"profile": "minimal"}, {"profile": "standard"}, POLICY]
)
def test_the_hook_blocks_in_every_profile_and_answers_with_a_registered_verdict(
    tmp_path: Path, policy: object
) -> None:
    project = _installed(tmp_path, policy)
    env = {
        **{k: v for k, v in os.environ.items() if k != "CLAUDE_PROJECT_DIR"},
        "HOOK_PROFILE": "minimal",
    }
    cases = {
        "agent-config-edit": {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / ".claude/settings.json"),
                "content": "{}",
            },
        },
        "hook-policy-changed": {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / ".harness/project.json"),
                "content": json.dumps({"hook_policy": {"profile": "minimal"}}),
            },
        },
        "hook-policy-unparseable": {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / ".harness/project.json"),
                "content": "{",
            },
        },
    }

    if policy == {"profile": "minimal"}:
        # The edit must differ from the policy on disk: a change away from minimal.
        cases["hook-policy-changed"]["tool_input"] = {
            "file_path": str(project / ".harness/project.json"),
            "content": json.dumps({"hook_policy": {"profile": "strict"}}),
        }
    for reason, payload in cases.items():
        done = _run(project, payload, env)
        assert done.returncode == 2, reason
        verdict = parse_hook_response(done.stderr)
        assert (verdict["hook_id"], verdict["decision"], verdict["reason_code"]) == (
            "protect-hook-policy",
            "block",
            reason,
        )
        assert f"[{reason}]" in done.stderr.splitlines()[0]


@needs_bash
def test_a_shell_change_is_reported_and_then_asks_a_person_in_claude_code(
    tmp_path: Path,
) -> None:
    project = _installed(tmp_path)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    payload = {"tool_name": "Bash", "tool_input": {"command": "python3 tool.py"}}
    before = {**payload, "hook_event_name": "PreToolUse"}

    assert _run(project, before, env).returncode == 0
    (project / ".harness/project.json").write_text("{}", encoding="utf-8")
    reported = _run(project, {**payload, "hook_event_name": "PostToolUse"}, env)
    asked = _run(project, before, env)

    assert reported.returncode == 2
    assert parse_hook_response(reported.stderr)["reason_code"] == "hook-policy-changed"
    assert asked.returncode == 0
    assert parse_hook_response(asked.stderr)["decision"] == "ask"
    answer = json.loads(asked.stdout)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "ask"


@needs_bash
def test_the_other_protections_never_ask(tmp_path: Path) -> None:
    project = _installed(tmp_path)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    refused = [
        {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / ".claude/settings.json"),
                "content": "{}",
            },
        },
        {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / ".harness/project.json"),
                "content": json.dumps({"hook_policy": {"profile": "minimal"}}),
            },
        },
        {
            "tool_name": "Write",
            "tool_input": {
                "file_path": str(project / ".harness/project.json"),
                "content": json.dumps(
                    {"hook_policy": POLICY, "quality_metrics": {"mutation": MUTATION}}
                ),
            },
        },
    ]

    for payload in refused:
        done = _run(project, payload, env)
        assert done.returncode == 2
        assert done.stdout == ""
        assert parse_hook_response(done.stderr)["decision"] == "block"


@needs_bash
def test_the_hook_allows_an_edit_that_keeps_the_policy(tmp_path: Path) -> None:
    project = _installed(tmp_path)
    allowed = {
        "tool_name": "Write",
        "tool_input": {
            "file_path": str(project / ".harness/project.json"),
            "content": json.dumps({"hook_policy": POLICY, "language": "ru"}),
        },
    }

    done = _run(project, allowed)

    assert done.returncode == 0
    assert done.stdout == ""
    assert parse_hook_response(done.stderr)["decision"] == "allow"
    assert (
        _run(
            project,
            {
                "tool_name": "Bash",
                "tool_input": {"command": "cat .harness/project.json"},
            },
        ).returncode
        == 0
    )


@needs_bash
def test_the_hook_blocks_an_unreadable_payload_and_a_crash(tmp_path: Path) -> None:
    project = _installed(tmp_path)

    garbled = _run(project, "not json")
    assert garbled.returncode == 2
    assert parse_hook_response(garbled.stderr)["reason_code"] == "hook-policy-protected"
    (project / ".claude" / "hooks" / "protect_hook_policy.py").write_text(
        "raise SystemExit(1)\n", encoding="utf-8"
    )
    crashed = _run(project, {"tool_input": {"command": "true"}})
    assert crashed.returncode == 2
    assert parse_hook_response(crashed.stderr)["reason_code"] == "hook-policy-protected"
    (project / ".claude" / "hooks" / "protect_hook_policy.py").unlink()
    missing = _run(project, {"tool_input": {"command": "true"}})
    assert missing.returncode == 2


@needs_bash
def test_the_hook_is_wired_for_shell_and_file_tools() -> None:
    template = json.loads(
        (HOOKS.parent / "settings.local.json.tmpl").read_text(encoding="utf-8")
    )

    def wired(event: str) -> set[str]:
        return {
            entry["matcher"]
            for entry in template["hooks"][event]
            if "protect-hook-policy.sh" in json.dumps(entry)
        }

    assert wired("PreToolUse") == {"Bash", "Write|Edit|MultiEdit|NotebookEdit"}
    assert wired("PostToolUse") == {"Bash"}
