"""Одна проверка на все правила и все ИИ: таблица действий `actions.py`."""

from __future__ import annotations

from pathlib import Path

import pytest

from .actions import REASONS_OF_STATE, TABLE, WAYS_OUT, Rows
from .support import (
    ISSUE,
    RULES,
    RUNTIMES,
    Action,
    Call,
    Mcp,
    Site,
    config,
    delivered,
    judge,
    make_project,
    rule_module,
    told,
)


def _wrong(runtime: str, rows: Rows, site: Site) -> list[str]:
    """Действия таблицы, на которые ИИ получил не тот ответ."""
    root = site.checkouts[rows.where]
    expected: list[tuple[str, str, Action]] = [
        ("block", reason, action)
        for reason, actions in rows.refused.items()
        for action in actions
    ]
    expected += [("allow", "ok", action) for action in rows.allowed]
    wrong = []
    for decision, reason, template in expected:
        action = site.fill(template, root)
        outcome = judge(runtime, action, root)
        if outcome is None:
            continue
        known = not isinstance(action, Call) or action.known
        if known and not delivered(runtime, action, root):
            wrong.append(f"настройки ИИ не отдают действие hook-у: {action!r}")
        found = outcome.of(rows.rule)
        harmless = isinstance(action, Mcp) or not known
        if harmless and decision == "allow" and not found[1]:
            continue  # Вызов ничего не меняет: правилам нечего проверять.
        if found != (decision, reason):
            wrong.append(f"{found} вместо {(decision, reason)}: {action!r}")
        refused = any(v.decision == "block" for v in outcome.verdicts.values())
        if outcome.stopped != refused:
            wrong.append(f"ИИ понял ответ иначе ({outcome.answer}): {action!r}")
    return wrong


@pytest.mark.parametrize("runtime", RUNTIMES)
@pytest.mark.parametrize("rows", TABLE, ids=lambda rows: f"{rows.rule}@{rows.where}")
def test_every_ai_gets_the_decision_of_the_table(
    site: Site, rows: Rows, runtime: str
) -> None:
    if runtime not in rows.runtimes:
        pytest.skip("у этого ИИ нет таких действий")
    wrong = _wrong(runtime, rows, site)
    assert not wrong, "\n".join(wrong)


def test_the_table_covers_every_ai_and_every_reason() -> None:
    """Новый ИИ и новая причина отказа не остаются без строк в таблице."""
    assert set(RUNTIMES) == set(rule_module("adapters").names())
    covered = {(rows.rule, reason) for rows in TABLE for reason in rows.refused}
    missing = {
        (rule.hook_id, reason)
        for rule in RULES
        if rule.guards and not rule.agent
        for reason in rule.reasons
        if reason not in REASONS_OF_STATE
    } - covered
    assert not missing


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_refusal_names_the_way_out(site: Site, runtime: str, tmp_path: Path) -> None:
    root = site.checkouts[ISSUE]
    # Рядом с выходом модель видит и команду, которой отказ снимает человек.
    variables = {"XDG_STATE_HOME": str(tmp_path)}
    for action, way_out in WAYS_OUT:
        filled = site.fill(action, root)
        outcome = judge(runtime, filled, root, variables=variables)
        if outcome is not None:
            assert way_out in told(runtime, outcome), action


@pytest.mark.parametrize("runtime", RUNTIMES)
@pytest.mark.parametrize(
    ("policy", "profile"),
    [
        ({"profile": "minimal"}, "minimal"),
        ({"profile": "standard"}, "standard"),
        ({"profile": "strict"}, "strict"),
        # Правила не видят роль, поэтому действует самый строгий профиль политики.
        (
            {
                "profile": "minimal",
                "escalations": [{"roles": ["qa"], "profile": "standard"}],
            },
            "standard",
        ),
        (None, "standard"),
        ({"profile": "unknown"}, "strict"),
        ({"profile": "minimal", "escalations": "x"}, "strict"),
    ],
    ids=["minimal", "standard", "strict", "escalated", "absent", "unknown", "broken"],
)
def test_no_profile_role_or_environment_switches_a_critical_rule_off(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    runtime: str,
    policy: object,
    profile: str,
) -> None:
    root = make_project(
        tmp_path / "project", {".harness/project.json": config(hook_policy=policy)}
    )
    for name in ("HOOK_PROFILE", "HARNESS_HOOK_PROFILE", "HARNESS_ROLE"):
        monkeypatch.setenv(name, "minimal")
    role: dict[str, object] = {"role": "qa", "agent_type": "qa", "profile": "minimal"}
    for command, rule, reason in (
        ("git reset --hard", "block-dangerous-git", "dangerous-git"),
        ("git commit -m x", "block-direct-master", "direct-commit"),
        ("gh pr merge 1", "block-pr-merge", "pr-merge"),
        ("git checkout -b badname", "check-branch-name", "branch-name"),
        ("gh pr create --fill", "require-qa-gate", "qa-gate-missing"),
    ):
        outcome = judge(runtime, command, root, extra=role)
        assert outcome is not None and outcome.stopped, command
        assert outcome.of(rule) == ("block", reason), command
    # Для сравнения: профиль прочитан, и некритичное правило от него зависит.
    outcome = judge(runtime, "make lint", root, extra=role)
    assert outcome is not None
    softened = "warn" if profile == "minimal" else "block"
    assert outcome.of("require-bounded-check") == (softened, "unbounded-check")
    assert outcome.stopped is (profile != "minimal")


# Команда и она же с подставленными переменными, значение которых известно до запуска.
EXPANDED = {
    "D=/tmp/x; git -C $D status": " git -C /tmp/x status",
    # Имя внутри значения, например буква диска Windows, ничего не присваивает.
    "D=D:/x; git -C $D status": " git -C D:/x status",
    "x=/srv/x; y=/x; ls $x $y": " ls /srv/x /x",
    'D=/tmp/x && cd "${D}"': ' cd "/tmp/x"',
    "A=1 B='a b'\n$B $A": "a b 1",
    "SUB=commit; $GIT $SUB": " $GIT commit",
    "D=/a; echo 'x'; git -C $D status": " echo 'x'; git -C /a status",
    'D=/a; echo "don\'t"; git -C $D status': ' echo "don\'t"; git -C /a status',
}
# Значение неизвестно или переменная стоит там, где оболочка её не подставляет.
KEPT = [
    "D=/a git -C $D status",
    "D=/a & git -C $D status",
    "false; D=/a; git -C $D status",
    "D=/a; D=/b; git -C $D status",
    "D=/a; read D; git -C $D status",
    "D=/a; for D in b c; do git -C $D status; done",
    "D=/a; echo '$D'; git -C $D status",
    "D=/a; echo 'x' '$D'; git -C $D status",
    "D=/a; echo \"$(awk '{print $D}' f)\"",
    "D=/a; echo \\$D",
    "D=$(pwd); git -C $D status",
    "D=~/x; git -C $D status",
    "PATH=/x; $PATH/git status",
    "GIT_DIR=/x; git -C $GIT_DIR status",
]


def test_a_command_is_read_with_the_variables_it_sets() -> None:
    parse = rule_module("shell_parser").parse
    for command, expected in {**EXPANDED, **{text: text for text in KEPT}}.items():
        assert parse(command).commands == parse(expected).commands
