"""Критичный guard protect-hook-policy (issue #794): правки политики hooks и shell-запись в project.json."""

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
    assert _bash(project, "sed -i s/a/b/ alias.json") == "hook-policy-protected"
    assert _bash(project, "echo x > alias.json") == "hook-policy-protected"


def test_the_waivers_refusal_names_the_file_and_the_way_out(project: Path) -> None:
    payload = {
        "tool_name": "Write",
        "tool_input": {"file_path": WAIVERS, "content": "[]"},
        "cwd": str(project),
    }

    with pytest.raises(guard.Refusal) as refused:
        guard.decide(payload, str(project))

    assert WAIVERS in refused.value.message
    assert "--body-file" in refused.value.message
    assert refused.value.ask is False


def test_a_namesake_of_the_waivers_file_elsewhere_is_not_protected(
    project: Path,
) -> None:
    assert _write(project, "tests/fixtures/mutation-waivers.json", "[]") is None


# -- Bash: a shell write to .harness/project.json -------------------------------------------------

SHELL_WRITES = [
    "echo x > .harness/project.json",
    "echo x >> .harness/project.json",
    "echo x >| .harness/project.json",
    "echo x &> .harness/project.json",
    "echo x 2> .harness/project.json",
    ": > .harness/project.json",
    "cat a.json > .harness/project.json",
    ">.harness/project.json",
    "cat > .harness/project.json <<'EOF'\n{}\nEOF",
    'echo x > ".harness/project.json"',
    "echo x > ./.harness/../.harness/project.json",
    "sed -i s/a/b/ .harness/project.json",
    "sed -i.bak s/a/b/ .harness/project.json",
    "sed -ni p .harness/project.json",
    "sed --in-place s/a/b/ .harness/project.json",
    "echo x | tee .harness/project.json",
    "tee -a .harness/project.json < a.json",
    "cp a.json .harness/project.json",
    "mv a.json .harness/project.json",
    "install a.json .harness/project.json",
    "dd if=a.json of=.harness/project.json",
    "truncate -s 0 .harness/project.json",
    "ln -sf a.json .harness/project.json",
    "rm .harness/project.json",
    "rm -rf .harness",
    "mv .harness .harness-old",
    "rsync -a src/ .harness/",
    "git checkout -- .harness/project.json",
    "git restore .harness/project.json",
    "python3 -c \"open('.harness/project.json','w').write('{}')\"",
    "perl -pi -e 's/a/b/' .harness/project.json",
    "bash -c 'sed -i s/a/b/ .harness/project.json'",
    "env sed -i s/a/b/ .harness/project.json",
    "sudo tee .harness/project.json",
    "cd .harness && sed -i s/a/b/ project.json",
    "cd .harness; echo x > project.json",
    "sed -i s/a/b/ .harness/proj*.json",
    "sed -i s/a/b/ .harness/project.js[o]n",
    'sed -i "s/a/$X/" .harness/project.json',
    'echo "$(date)" > .harness/project.json',
    "f=.harness/project.json; echo x > $f",
    "echo `date` > .harness/project.json",
    "(echo x > .harness/project.json)",
    "true && echo x > .harness/project.json",
    "echo x | sed -i p .harness/project.json",
    # The directory as the target: the file is replaced together with the hook_policy key.
    "git checkout HEAD~1 -- .harness",
    "git restore --source=HEAD~1 .harness",
    "git restore --source=HEAD~1 .harness/",
    "git checkout HEAD~1 -- .harness/proj*",
    "git checkout HEAD~1 -- .harn*",
    "cp -r /nonexistent/dir/. .harness/",
    "cp -r /nonexistent/dir .harness",
    "tar -C .harness -xf /nonexistent/x.tar",
    "tar -xf /nonexistent/x.tar --directory=.harness/ -C .harness",
    "unzip /nonexistent/x.zip -d .harness",
    "cd .harness && cp /nonexistent/x .",
    "cp /nonexistent/x .harness/project.json",
    # A wrapper runs the program after its options: that program decides.
    "command sed -i s/a/b/ .harness/project.json",
    "command -p cp a.json .harness/project.json",
    "command command tee .harness/project.json",
    "command cd .harness && cp /nonexistent/x .",
    "env LC_ALL=C sed -i s/a/b/ .harness/project.json",
    "env F=.harness/project.json python3 x.py",
    "sudo -u root cp a.json .harness/project.json",
    "sudo -n -- mv a.json .harness/project.json",
    "timeout 5 git checkout HEAD~1 -- .harness",
    "timeout -s KILL 5 dd if=a.json of=.harness/project.json",
    "sudo env LC_ALL=C timeout 5 tee .harness/project.json",
    # The value of a wrapper option is not the program, even when it names a reader.
    "env -u ls cp a.json .harness/project.json",
    "env -iu ls cp a.json .harness/project.json",
    "env --unset ls cp a.json .harness/project.json",
    "sudo -nu ls cp a.json .harness/project.json",
    "sudo --user ls tee .harness/project.json",
    # An option the wrapper table does not know keeps the wrapper as the program.
    "env -C .harness cp /nonexistent/x .",
    "env -S 'sed -i s/a/b/ .harness/project.json'",
    "sudo -e .harness/project.json",
    "sudo -D .harness cp /nonexistent/x .",
]


@pytest.mark.parametrize("command", SHELL_WRITES)
def test_a_shell_write_to_the_project_config_is_blocked(
    project: Path, command: str
) -> None:
    assert _bash(project, command) == "project-json-shell-write"


def test_a_shell_write_through_an_absolute_path_or_a_symlink_is_blocked(
    project: Path,
) -> None:
    absolute = project / ".harness" / "project.json"
    _link(project / "alias.json", absolute)

    assert _bash(project, f"sed -i s/a/b/ {absolute}") == "project-json-shell-write"
    assert (
        _bash(project, f"echo x > {absolute}", cwd=project / "src")
        == "project-json-shell-write"
    )
    assert _bash(project, "sed -i s/a/b/ alias.json") == "project-json-shell-write"
    assert _bash(project, "echo x > alias.json") == "project-json-shell-write"


SHELL_READS = [
    "cat .harness/project.json",
    "grep -n hook_policy .harness/project.json",
    "grep -rn '.harness/project.json' harness/",
    "head -n 5 .harness/project.json",
    "sed -n 1,5p .harness/project.json",
    "jq .hook_policy .harness/project.json",
    "git diff .harness/project.json",
    "git -C . status --short .harness/project.json",
    "git add .harness/project.json",
    "git commit -m 'docs: describe .harness/project.json'",
    "git commit -m \"$(cat <<'EOF'\nfix: handle project.json\nEOF\n)\"",
    "ls -la .harness",
    "cd .harness && cat project.json",
    "wc -l .harness/project.json",
    "cat .harness/project.json | grep hook",
    "diff .harness/project.json a.json",
    "echo hello > notes.txt",
    "echo 'see .harness/project.json' > notes.txt",
    "python3 -m pytest -q tests",
    "sed -i s/a/b/ src/app.py",
    "tee out.log < in.txt",
    "mv a.txt b.txt",
    "git checkout feature/issue-1-demo",
    'git commit -m "$(date)"',
    "harness health .",
    "git -C .harness status",
    "git -C .harness diff --stat",
    "ls -la .harness/",
    "cp a.txt .harness/notes.txt",
    "python3 .harness/orchestration/coordinator.py --repo . ledger validate",
    "tar -xf /nonexistent/x.tar -C build",
    "git checkout HEAD~1 -- harness/",
    # A reading program behind a wrapper.
    "cd . && command ls -a .harness | head; command ls .harness/.venv/bin 2>&1| head -3; "
    "command ls .claude/hooks; sed -n 300,395p harness/console/server.py",
    "command ls -lt --time-style=+%H:%M .harness/.sandboxes/runs/tests",
    "command ls -a .harness",
    "command -p ls -la .harness",
    "env LC_ALL=C ls -la .harness",
    "env -u LANG ls .harness",
    "sudo -u root ls -la .harness",
    "sudo -n -- cat .harness/project.json",
    "timeout 5 ls -la .harness",
    "timeout -k 1 -s KILL 30 sed -n 1,5p .harness/project.json",
    "sudo env LC_ALL=C timeout 5 grep -n hook_policy .harness/project.json",
    "sudo --user=root ls .harness",
    "sudo --user root -- ls .harness",
    "env --unset LANG -i ls .harness",
    "timeout --kill-after=1 --signal KILL 30 ls .harness",
    "timeout -vk 1 30 ls .harness",
    # The file is a source, not the target.
    "cp .harness/project.json /tmp/project-copy",
    "cp -r .harness /tmp/harness-copy",
    "rsync -a .harness/project.json /tmp/copy",
    "python3 -m json.tool .harness/project.json",
    "cut -d: -f1 .harness/project.json",
    # A tracker CLI sends the text and writes no project file.
    'gh issue comment 1 --body "edit project.json"',
    "gh issue list --json body --jq '.[] | select(.body | test(\"project.json\"))'",
    # `find` without actions only lists names (#1696).
    "find .harness -name code-review-delta.md",
    "cat a.md 2>/dev/null || find .harness -name a.md -not -path '*/.sandboxes/*'",
]

# The words around a source can still make it a target, or hide where the target is.
SOURCE_LOOKALIKES = [
    "python3 -m json.tool a.json .harness/project.json",
    "cp -t .harness a.json",
    "cp -l .harness/project.json /tmp/hard-link",
    "rsync -a src/ .harness/ --exclude foo",
    "gh release download v1 --dir .harness",
    *(
        f"find .harness -name x {action}"
        for action in (
            "-delete",
            "-exec rm {} +",
            "-execdir rm {} +",
            "-ok rm {} +",
            "-okdir rm {} +",
            "-fprint out",
            "-fprint0 out",
            "-fprintf out %p",
            "-fls out",
        )
    ),
    # Fail closed by design: another program whose argument names the file may write it.
    "node format.mjs .harness/project.json",
]


@pytest.mark.parametrize("command", SHELL_READS)
def test_reading_or_unrelated_writes_are_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) is None


@pytest.mark.parametrize("command", SOURCE_LOOKALIKES)
def test_a_possible_target_still_needs_confirmation(
    project: Path, command: str
) -> None:
    waivers_command = command.replace("project.json", "mutation-waivers.json")

    assert _bash(project, command) == "project-json-shell-write"
    if waivers_command != command:  # some commands name only the directory
        assert _bash(project, waivers_command) == "hook-policy-protected"


# Writes by a program that otherwise only reads, and code handed to an interpreter as data.
INDIRECT_WRITES = [
    "sed 'w {file}' a.json",
    "sed -n '/x/w {file}' a.json",
    "sed 's/a/b/gw {file}' a.json",
    "sed 'w./{file}' a.json",
    "git show HEAD:a.json --output={file}",
    "git diff --output {file}",
    "git log -1 --output={file}",
    "echo $X >& {file}",
    "python3 - <<'EOF'\nopen('{file}', 'w').write('x')\nEOF",
    "python3 <<EOF\nopen('{file}', 'w').write('x')\nEOF",
    "uv run python - <<'EOF'\nopen('{file}', 'w').write('x')\nEOF",
    "sudo env A=1 python3 - <<'EOF'\nopen('{file}', 'w').write('x')\nEOF",
    "bash <<'EOF'\nrm {file}\nEOF",
    "bash -euo pipefail <<'EOF'\nrm {file}\nEOF",
    "bash <<< 'rm {file}'",
    "cat <<'EOF' | sh\nrm {file}\nEOF",
    "node - <<'EOF'\nrequire('fs').writeFileSync('{file}', 'x')\nEOF",
]
READS_NEXT_TO_A_WRITE = [
    "sed -n '/w/p' {file}",
    "git diff --output=out.txt {file}",
    "git diff --output out.txt -- {file}",
    "cat > notes.txt <<'EOF'\nsee {file}\nEOF",
    "git commit -F - <<'EOF'\nfix: describe {file}\nEOF",
    "cat {file} | python3 -c 'import sys; print(sys.stdin.read())'",
    "python3 tool.py <<'EOF'\nsee {file}\nEOF",
    "cat {file} 2>&1",
]
PROTECTED_FILES = [
    (".harness/project.json", "project-json-shell-write"),
    (".harness/mutation-waivers.json", "hook-policy-protected"),
]


@pytest.mark.parametrize(("file", "reason"), PROTECTED_FILES)
@pytest.mark.parametrize("command", INDIRECT_WRITES)
def test_an_indirect_shell_write_is_blocked(
    project: Path, command: str, file: str, reason: str
) -> None:
    assert _bash(project, command.replace("{file}", file)) == reason


@pytest.mark.parametrize(("file", "reason"), PROTECTED_FILES)
@pytest.mark.parametrize("command", READS_NEXT_TO_A_WRITE)
def test_a_read_next_to_an_unrelated_write_is_allowed(
    project: Path, command: str, file: str, reason: str
) -> None:
    assert _bash(project, command.replace("{file}", file)) is None


# -- Bash: a shell write to .harness/mutation-waivers.json -----------------------------------------

WAIVERS_SHELL_WRITES = [
    "echo '[]' > .harness/mutation-waivers.json",
    "echo x >> .harness/mutation-waivers.json",
    "cat > .harness/mutation-waivers.json <<'EOF'\n[]\nEOF",
    "touch .harness/mutation-waivers.json",
    "tee .harness/mutation-waivers.json < a.json",
    "sed -i s/a/b/ .harness/mutation-waivers.json",
    "cp a.json .harness/mutation-waivers.json",
    "mv .harness/mutation-waivers.json /nonexistent/w.json",
    "rm -f .harness/mutation-waivers.json",
    "git rm .harness/mutation-waivers.json",
    "git checkout HEAD~1 -- .harness/mutation-waivers.json",
    "git restore .harness/mutation-waivers.json",
    "python3 -c \"open('.harness/mutation-waivers.json','w').write('[]')\"",
    "bash -c 'rm .harness/mutation-waivers.json'",
    "sudo -u root rm .harness/mutation-waivers.json",
    "cd .harness && rm mutation-waivers.json",
    "cd .harness; echo x > mutation-waivers.json",
    "rm .harness/mutation-*.json",
    # Outside the strict subset the text of the command decides.
    'echo "$(date)" > .harness/mutation-waivers.json',
    "f=.harness/mutation-waivers.json; echo x > $f",
    "(rm .harness/mutation-waivers.json)",
]


@pytest.mark.parametrize("command", WAIVERS_SHELL_WRITES)
def test_a_shell_write_to_the_mutation_waivers_is_refused_without_a_question(
    project: Path, command: str
) -> None:
    (project / WAIVERS).write_text("[]", encoding="utf-8")
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(project),
    }

    with pytest.raises(guard.Refusal) as refused:
        guard.decide(payload, str(project))

    assert refused.value.code == "hook-policy-protected"
    assert refused.value.ask is False
    assert WAIVERS in refused.value.message


@pytest.mark.parametrize(
    "command",
    [
        "cat .harness/mutation-waivers.json",
        "jq . .harness/mutation-waivers.json",
        "git diff .harness/mutation-waivers.json",
        "git add .harness/mutation-waivers.json",
        "cp .harness/mutation-waivers.json /tmp/waivers-copy",
        "python3 -m json.tool .harness/mutation-waivers.json",
        "find .harness -name mutation-waivers.json",
        'gh issue comment 1 --body "see mutation-waivers.json"',
        "cp .harness/notes.txt notes.txt",
        "python3 -m pytest -q tests/orchestration/test_mutation_waivers.py",
    ],
)
def test_reading_the_mutation_waivers_is_allowed(project: Path, command: str) -> None:
    (project / WAIVERS).write_text("[]", encoding="utf-8")

    assert _bash(project, command) is None


@pytest.mark.parametrize(
    "command",
    [
        "sed -i s/a/b/ .harness/project.json && rm .harness/mutation-waivers.json",
        "rm .harness/mutation-waivers.json; sed -i s/a/b/ .harness/project.json",
        "rm .harness/project.json .harness/mutation-waivers.json",
        "echo $(date) > .harness/project.json; rm .harness/mutation-waivers.json",
        "rm .harness/*.json",
    ],
)
def test_a_waivers_refusal_wins_over_the_question_about_the_project_config(
    project: Path, command: str
) -> None:
    (project / WAIVERS).write_text("[]", encoding="utf-8")

    assert _bash(project, command) == "hook-policy-protected"


@pytest.mark.parametrize(
    "command", ["rm -rf .harness", "mv .harness old", "cp -r /nonexistent/. .harness/"]
)
def test_a_write_to_the_whole_directory_asks_even_with_waivers_inside(
    project: Path, command: str
) -> None:
    (project / WAIVERS).write_text("[]", encoding="utf-8")

    with pytest.raises(guard.Refusal) as refused:
        guard.check_bash(command, str(project), str(project))

    assert refused.value.code == "project-json-shell-write"
    assert refused.value.ask is True
    assert WAIVERS in refused.value.message


def test_a_shell_patch_to_the_mutation_waivers_is_blocked(project: Path) -> None:
    patch = (
        "apply_patch <<'EOF'\n*** Begin Patch\n*** Add File: .harness/mutation-waivers.json\n"
        "+[]\n*** End Patch\nEOF"
    )

    assert _bash(project, patch) == "hook-policy-protected"
    assert _bash(project, f"echo start; {patch}") == "hook-policy-protected"


# -- Bash: a shell write to the hooks settings and directories -------------------------------------

CONFIG_WRITES = [
    "echo '{}' > .claude/settings.json",
    "echo '{}' >> .claude/settings.local.json",
    "cd .claude && echo '{}' > settings.json",
    'echo "$(date)" > .claude/settings.json',
    "(echo x > .claude/hooks/block-pr-merge.sh)",
    "rm -rf .claude/hooks",
    "rm -rf .claude",
    "rm -rf ./.claude/",
    "rm .claude/hooks/*.sh",
    "cd .claude && rm settings.local.json",
    "cd .claude/hooks && rm x.sh; echo $?",
    "sed -i s/a/b/ .claude/hooks/check-branch-name.sh",
    "perl -pi -e s/a/b/ .claude/hooks/check-branch-name.sh",
    "chmod -x .claude/hooks/check-branch-name.sh",
    "truncate -s 0 .claude/hooks/check-branch-name.sh",
    "echo x | tee .claude/hooks/check-branch-name.sh",
    "cp /tmp/x.sh .claude/hooks/x.sh",
    "cp /tmp/settings.json .claude/",
    "cp -r /tmp/other/. .claude/",
    "cp --target-directory=.claude/hooks /tmp/x.sh",
    "mv .claude/hooks /tmp/hooks",
    "mv .claude .claude-old",
    "ln -sf /tmp/x .claude/settings.json",
    "dd if=/dev/null of=.claude/settings.json",
    "tar -xf /tmp/x.tar -C .claude",
    "rm .codex/hooks.json",
    "rm -rf .codex/hooks",
    "sudo rm -rf .claude/hooks",
    "timeout 5 rm -rf .claude/hooks",
    "bash -c 'rm -rf .claude/hooks'",
    "D=.claude/hooks; rm -rf $D",
    # The value is unknown, but the tail of the path names the protected directory.
    'rm -rf "$CLAUDE_PROJECT_DIR/.claude/hooks"',
    "cp /tmp/x.sh ${CLAUDE_PROJECT_DIR}/.claude/hooks/x.sh",
    'echo x > "$CLAUDE_PROJECT_DIR/.claude/settings.json"',
    'ROOT="$(git rev-parse --show-toplevel)"; rm -rf "$ROOT/.claude"',
    "rm -rf $HOME/.claude/settings.json",
    'cd .claude && rm -rf "$PWD/hooks"',
    'if true; then rm -rf "$CLAUDE_PROJECT_DIR/.claude/hooks"; fi',
    'for f in a b; do echo x > "$CLAUDE_PROJECT_DIR/.claude/hooks/$f"; done',
    "find .claude/hooks -name '*.sh' -delete",
    "find .claude/hooks -name '*.sh' -exec rm {} +",
    "git checkout HEAD~1 -- .claude/hooks",
    "git restore --source=HEAD~1 .claude",
    "git rm -r .claude/hooks",
    "python3 -c \"open('.claude/settings.json', 'w').write('{}')\"",
    "python3 -c \"import shutil; shutil.rmtree('.claude/hooks')\"",
    # A shell runs the heredoc body as commands.
    "bash <<'EOF'\nrm -rf .claude/hooks\nEOF",
    "bash -s <<EOF\necho x > .claude/settings.json\nEOF",
    "echo x && bash <<'EOF'\ncd .claude && rm -rf hooks\nEOF",
    "cat <<'EOF' | sh\nrm .claude/settings.json\nEOF",
    # Python runs it as code: a call that writes to a literal path.
    "python3 - <<'EOF'\nopen('.claude/settings.json', 'w').write('{}')\nEOF",
    "python3 <<'EOF'\nfrom pathlib import Path\np = Path('.claude/settings.json')\np.write_text('{}')\nEOF",
    "python3 <<'EOF'\nfrom pathlib import Path\nPath('.claude/settings.json').open('w')\nEOF",
    "python3 <<'EOF'\nfrom pathlib import Path\nPath('.claude/hooks').replace('/tmp/h')\nEOF",
    "python3 - <<'EOF' && echo ok\nimport shutil\nshutil.rmtree('.claude/hooks')\nEOF",
    "uv run python - <<'EOF'\nimport shutil\nshutil.copy('/tmp/x.sh', '.claude/hooks/x.sh')\nEOF",
    "cd .claude && python3 - <<'EOF'\nwith open('settings.json', mode='a') as f:\n    f.write('x')\nEOF",
    "python3 <<'EOF'\nfrom pathlib import Path\nPath('/srv/x').rename('.claude/settings.json')\nEOF",
    # The name of a source inside the destination directory.
    "cp -r /srv/main/.claude .",
    "rsync -a /srv/main/.claude .",
    "cp -r /srv/main/hooks .claude/",
    # A redirection inside a nested shell, without a program and under a substitution.
    "bash -c 'echo {} > .claude/settings.json'",
    "timeout 5 bash -lc 'echo {} > .claude/settings.json'",
    "bash -c 'cd .claude/hooks && rm -f a.sh'",
    "> .claude/settings.json",
    "echo '{}' > \"$(git rev-parse --show-toplevel)/.claude/settings.json\"",
    "rm -rf $(git rev-parse --show-toplevel)/.claude/hooks",
    "x=$(rm -rf .claude/hooks)",
    'for f in a b; do echo x > ".claude/hooks/$f"; done',
    "D=.claude/hooks; echo 'clean'; rm -rf $D",
    # `cd` back to the project from a temporary directory.
    "cd /tmp/build && make; cd - && rm -rf .claude/hooks",
    "pushd /tmp/build >/dev/null; make; popd >/dev/null; rm -rf .claude/hooks",
    'cd /tmp/build && make && cd "$CLAUDE_PROJECT_DIR" && rm -rf .claude/hooks',
    # In-place edits.
    "find .claude/hooks -name '*.sh' -exec sed -i 's/a/b/' {} +",
    "find . -path './.claude/hooks/*' -delete",
    "find /srv/new -name '*.sh' -exec cp {} .claude/hooks/ \\;",
    "perl -0777pi -e 's/a/b/' .claude/settings.json",
    "rsync -av --delete /srv/hooks/ .claude/hooks/",
    "git clean -fdx .claude",
    "git restore --staged --worktree .claude/settings.json",
    "git stash push -- .claude/settings.json",
    # The hard refusal wins over the question about project.json in the same command.
    "rm -rf .claude/hooks .harness/project.json",
]


@pytest.mark.parametrize("command", CONFIG_WRITES)
def test_a_shell_write_to_the_hooks_config_is_blocked(
    project: Path, command: str
) -> None:
    assert _bash(project, command) == "agent-config-edit"


CONFIG_READS = [
    "ls -la .claude/hooks",
    "cat .claude/settings.json | head",
    "grep -rn exit .claude/hooks > /tmp/out.txt",
    "bash .claude/hooks/check-branch-name.sh < /tmp/payload.json",
    "bash -n .claude/hooks/check-branch-name.sh",
    "find .claude/hooks -name '*.sh' -exec bash -n {} \\;",
    "cp .claude/hooks/check-branch-name.sh /tmp/x.sh",
    "cp -r .claude/hooks /tmp/hooks-copy",
    "tar -czf /tmp/claude.tar.gz .claude",
    "git add .claude/settings.json",
    "git diff .claude",
    "python3 -c \"import json; print(json.load(open('.claude/settings.json')))\"",
    # Other files of the same directory, and other directories after `cd`.
    "rm -f .claude/skills/demo/SKILL.md",
    "cp -r skills/demo .claude/",
    "cd .claude/hooks && ls && cd ../.. && rm -f build.log",
    'cd .claude/hooks && ls; rm -f "$TMPDIR/x"',
    "rm -rf harness/project/hooks/__pycache__",
    # A copy in a temporary directory is not the configuration of the project.
    'cp -r .claude "$TMPDIR/" && rm -rf "$TMPDIR/.claude/hooks"',
    'D=$(mktemp -d); cp -r .claude "$D/"; rm -rf "$D/.claude/hooks"; echo x > "$D/.claude/settings.json"',
    'grep -rn exit "$CLAUDE_PROJECT_DIR/.claude/hooks"',
    # Heredoc code that reads the configuration or only mentions it.
    "bash <<'EOF'\nls .claude/hooks\nbash -n .claude/hooks/check-branch-name.sh\nEOF",
    "python3 - <<'EOF'\nimport json\nprint(json.load(open('.claude/settings.json')))\nopen('/tmp/out', 'w').write('x')\nEOF",
    "python3 - <<'EOF'\nimport shutil\nshutil.copy('.claude/hooks/a.sh', '/tmp/a.sh')\nEOF",
    "python3 - <<'EOF'\np = 'docs/a.md'\nt = open(p).read().replace('a', '.claude/settings.json')\nopen(p, 'w').write(t)\nEOF",
    "python3 - <<'EOF'\np = '.claude/settings.json'\nprint(p.replace('/', '_'))\nnames = [p]\nnames.remove(p)\nEOF",
    "python3 - <<'EOF'\ntext = '''rm -rf .claude/hooks'''\nopen('notes.md', 'w').write(text)\nEOF",
    "cat > notes.py <<'EOF'\nopen('.claude/settings.json', 'w').write('{}')\nEOF",
    # Python does not start code that it cannot parse.
    "python3 - <<'EOF'\nopen('.claude/settings.json', 'w'\nEOF",
    "python3 -c \"print(open('.claude/settings.json').read().replace('a', 'b'))\"",
    # An arrow or a redirection in a message, a comment and heredoc data.
    "git commit -m \"$(cat <<'EOF'\nfix: sync\n\n- harness/project/hooks -> .claude/hooks\nEOF\n)\"",
    'echo "installed -> .claude/hooks at $(date)"',
    "# save notes\ncat > notes.md <<'EOF'\necho x > .claude/settings.json\nEOF",
    # Filters and sources are not written.
    "find . -name '*.pyc' -not -path './.claude/*' -delete",
    "find . -path ./.claude -prune -o -name '__pycache__' -exec rm -rf {} +",
    "find .claude/hooks -name '*.sh' -exec cp {} /srv/copy/ \\;",
    "rsync -a --exclude .claude ./ /srv/copy/",
    "rsync -a --exclude=.claude ./ /srv/copy/",
    "rsync -av --delete .claude/hooks/ /srv/hooks-copy/",
    "tar -xzf a.tgz --exclude=.claude -C /srv/x",
    "git clean -fdx -e .claude",
    # The index, a dry run and a listing.
    "git restore --staged .claude/settings.json",
    "git clean -nd .claude",
    "git stash show -p stash@{0} -- .claude/settings.json",
    # Temporary directories by any name.
    "rm -rf /tmp/demo/.claude",
    "D=/tmp/demo; echo '{}' > $D/.claude/settings.json",
    'W="$TMPDIR/upd"; rsync -a .claude/ "$W/.claude/"',
    'rm -rf "${TMPDIR:-/tmp}/demo/.claude"',
    'cd "$TMPDIR/demo" && rm -rf .claude',
    'D=$(mktemp -d); cd "$D" && mkdir -p .claude/hooks && cp /x/a.sh .claude/hooks/',
]


@pytest.mark.parametrize("command", CONFIG_READS)
def test_reading_the_hooks_config_is_allowed(project: Path, command: str) -> None:
    assert _bash(project, command) is None


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        # The copy replaces the directory or the file of the project.
        ("cp -r /srv/main/.harness .", "project-json-shell-write"),
        ("rsync -a /srv/main/.harness .", "project-json-shell-write"),
        ("cp /srv/main/.harness/project.json .harness/", "project-json-shell-write"),
        (
            "cp /srv/main/.harness/mutation-waivers.json .harness/",
            "hook-policy-protected",
        ),
        # A copy elsewhere is not the file of the project, even over a file of the same name.
        ("cp -r .harness /srv/copy", None),
        ("cp -p .harness/project.json backup/", None),
    ],
)
def test_a_copy_is_decided_by_the_name_it_gets(
    project: Path, command: str, expected: str | None
) -> None:
    (project / "backup").mkdir()
    (project / "backup" / "project.json").write_text("{}", encoding="utf-8")

    assert _bash(project, command) == expected


def test_heredoc_operators_without_a_body_take_linear_time(project: Path) -> None:
    code = "\n".join(f"std::cout << value{i} << std::endl;" for i in range(3000))

    assert _bash(project, f"python3 -c '{code}'") is None


def test_a_copy_in_the_system_temp_is_not_the_project_config(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    temp = project / "system-temp"
    copy = temp / "demo" / ".claude"
    copy.mkdir(parents=True)
    root = project / "checkout"
    (root / ".claude" / "hooks").mkdir(parents=True)
    monkeypatch.setattr(guard.tempfile, "tempdir", str(temp))

    assert _bash(root, f"rm -rf {copy.as_posix()}") is None
    assert _bash(root, f"echo x > {copy.as_posix()}/settings.json") is None
    assert _bash(root, "rm -rf ../system-temp/demo/.claude/hooks") is None
    # A link from there still leads to the files of the project.
    _link(temp / "link", root / ".claude")
    assert _bash(root, "rm -rf ../system-temp/link/hooks") == "agent-config-edit"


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
                    _bash(project, "echo x > .harness/project.json"),
                    _edit(project, ".claude/settings.json", "a", "b"),
                    _edit(project, config, f'"{profile}"', '"other"'),
                    _bash(project, "cat .harness/project.json"),
                )
            )

    assert set(outcomes) == {
        ("project-json-shell-write", "agent-config-edit", "hook-policy-changed", None)
    }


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
        "project-json-shell-write": {
            "tool_name": "Bash",
            "tool_input": {"command": "sed -i s/a/b/ .harness/project.json"},
        },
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
def test_a_shell_write_asks_a_person_in_claude_code(tmp_path: Path) -> None:
    project = _installed(tmp_path)
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(project)}
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "sed -i s/a/b/ .harness/project.json"},
    }

    done = _run(project, payload, env)

    assert done.returncode == 0
    verdict = parse_hook_response(done.stderr)
    assert (verdict["hook_id"], verdict["decision"], verdict["reason_code"]) == (
        "protect-hook-policy",
        "ask",
        "project-json-shell-write",
    )
    answer = json.loads(done.stdout)["hookSpecificOutput"]
    assert answer["hookEventName"] == "PreToolUse"
    assert answer["permissionDecision"] == "ask"
    assert "description" in answer["permissionDecisionReason"]


def test_a_hard_refusal_in_the_same_command_wins_over_a_question(project: Path) -> None:
    patch = (
        "apply_patch <<'EOF'\n*** Begin Patch\n*** Update File: .claude/settings.json\n"
        "@@\n-a\n+b\n*** End Patch\nEOF"
    )

    assert _bash(project, "sed -i s/a/b/ .harness/project.json") == (
        "project-json-shell-write"
    )
    assert (
        _bash(project, f"sed -i s/a/b/ .harness/project.json && {patch}")
        == "agent-config-edit"
    )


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
        {
            "tool_name": "Bash",
            "tool_input": {"command": "echo x > .harness/mutation-waivers.json"},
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
    wired = {
        entry["matcher"]: [hook["command"] for hook in entry["hooks"]]
        for entry in template["hooks"]["PreToolUse"]
    }

    assert any("protect-hook-policy.sh" in command for command in wired["Bash"])
    assert any(
        "protect-hook-policy.sh" in command
        for command in wired["Write|Edit|MultiEdit|NotebookEdit"]
    )


def test_the_strict_lexer_records_redirection_targets() -> None:
    pr_commands = _load("pr_commands.py")

    assert pr_commands.strict_redirections("echo x > a.txt 2>> b.txt < c.txt") == [
        (">", "a.txt"),
        (">>", "b.txt"),
        ("<", "c.txt"),
    ]
    assert pr_commands.strict_redirections("cat <<'EOF' > out\nbody\nEOF") == [
        ("<<", "EOF"),
        (">", "out"),
    ]
    assert pr_commands.strict_redirections("echo $HOME > out") is None


# -- coordinator.py invocations mentioning .harness/project.json in CLI arguments (issue #1521) ---


COORDINATOR_ALLOWED = [
    (
        "python .harness/orchestration/coordinator.py --repo . batch create "
        '--ticket "#1463" --branch "feature/issue-1463-demo" --worktree "/tmp/wt" '
        '--goal "Keep .harness/project.json untouched" '
        '--definition-of-done "Assert project.schema.json has no standards key" '
        '--prohibited-change "Modifying .harness/project.json or harness/project/project.schema.json." '
        '--allowed-path "harness/standards/**"'
    ),
    (
        "python3 -u .harness/orchestration/coordinator.py --repo . batch preflight "
        '--ticket "#1463" --definition-of-done "Keep .harness/project.json unchanged"'
    ),
    (
        ".harness/.venv/bin/python .harness/orchestration/coordinator.py --repo . "
        'batch decide --batch b-1 --decision retry --note "Do not touch .harness/project.json"'
    ),
    (
        "env LC_ALL=C python3 .harness/orchestration/coordinator.py --repo . "
        'worktree commit --path /tmp/wt --message "docs: mention .harness/project.json"'
    ),
    (
        "python3 .harness/orchestration/coordinator.py --repo . "
        'dispatch create --batch b-1 --role developer --note "See .harness/project.json"'
    ),
    (
        "python3 .harness/orchestration/coordinator.py --repo . "
        'config validate --note ".harness/project.json"'
    ),
    (
        "cd . && python .harness/orchestration/coordinator.py --repo . "
        'batch preflight --ticket "#1463" --definition-of-done "Check .harness/project.json"'
    ),
]


COORDINATOR_BLOCKED = [
    "python .harness/orchestration/coordinator.py --repo . batch list > .harness/project.json",
    (
        "python .harness/orchestration/coordinator.py --repo . batch list "
        "&& sed -i s/a/b/ .harness/project.json"
    ),
    (
        "python3 -c \"open('.harness/project.json','w').write('{}')\" "
        ".harness/orchestration/coordinator.py"
    ),
    "python3 -m json.tool .harness/project.json .harness/orchestration/coordinator.py",
    (
        "python3 /tmp/evil/.harness/orchestration/coordinator.py --repo . "
        'batch create --prohibited-change ".harness/project.json"'
    ),
    (
        "cd /tmp/evil && python3 .harness/orchestration/coordinator.py --repo . "
        'batch create --prohibited-change ".harness/project.json"'
    ),
    (
        "python3 .harness/orchestration/coordinator.py --repo . dispatch send "
        "--dispatch d-1 --adapter /tmp/evil.py --adapter-arg .harness/project.json"
    ),
    "python3 .harness/orchestration/coordinator.py --repo . unknown-cmd .harness/project.json",
]


@pytest.mark.parametrize("command", COORDINATOR_ALLOWED)
def test_coordinator_cli_arguments_mentioning_project_config_are_allowed(
    project: Path, command: str
) -> None:
    assert _bash(project, command) is None


@pytest.mark.parametrize("command", COORDINATOR_BLOCKED)
def test_coordinator_cli_guard_keeps_redirects_wrappers_and_untrusted_scripts_blocked(
    project: Path, command: str
) -> None:
    assert _bash(project, command) == "project-json-shell-write"


def test_coordinator_cli_allows_main_checkout_coordinator_from_linked_worktree(
    tmp_path: Path,
) -> None:
    main = tmp_path / "main"
    (main / ".git" / "worktrees" / "issue-1463").mkdir(parents=True)
    (main / ".harness" / "orchestration").mkdir(parents=True)
    (main / ".harness" / "project.json").write_text("{}", encoding="utf-8")

    wt = tmp_path / "wt"
    (wt / ".harness").mkdir(parents=True)
    (wt / ".harness" / "project.json").write_text("{}", encoding="utf-8")
    (wt / ".git").write_text(
        f"gitdir: {main / '.git' / 'worktrees' / 'issue-1463'}\n", encoding="utf-8"
    )
    coordinator = main / ".harness" / "orchestration" / "coordinator.py"

    command = (
        f'python3 "{coordinator}" --repo "{main}" batch create '
        '--prohibited-change "Modifying .harness/project.json"'
    )

    assert _bash(wt, command) is None


def test_coordinator_cli_blocks_symlinked_coordinator_script(
    project: Path, tmp_path: Path
) -> None:
    evil = tmp_path / "evil.py"
    evil.write_text("print('evil')\n", encoding="utf-8")
    coord = project / ".harness" / "orchestration" / "coordinator.py"
    coord.parent.mkdir(parents=True, exist_ok=True)
    _link(coord, evil)

    command = (
        "python3 .harness/orchestration/coordinator.py --repo . "
        'batch create --prohibited-change "Modifying .harness/project.json"'
    )

    assert _bash(project, command) == "project-json-shell-write"
