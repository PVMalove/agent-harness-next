"""Тесты проверок состояния файлов проекта группы 'files'."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from harness import worktree_profiles
from harness.adapters import worktree_profile_lock
from harness.health import project_files
from harness.health.checks import files as checks
from harness.health.context import HealthContext
from tests.health._helpers import make_profile_checkouts

_PROJECT_TEMPLATE_DIR = Path(__file__).resolve().parents[2] / "harness" / "project"

_NO_CAPABILITY_LOCK: dict[str, object] = {"capabilities": []}
_ORCHESTRATION_LOCK: dict[str, object] = {"capabilities": ["backend-orchestration"]}


def _context(repo: Path, lock: dict[str, object] | None = None) -> HealthContext:
    """Создать контекст проверки с заданным lock-файлом."""
    return HealthContext(repo=repo, lock=lock, online=False)


def test_check_lock_fails_without_harness_lock(tmp_path: Path) -> None:
    """Проверить, что проверка файла lock завершается ошибкой при его отсутствии."""
    result = checks.check_lock(_context(tmp_path))

    assert result.id == "files.lock"
    assert result.group == "files"
    assert result.status == "fail"


def test_check_lock_ok_with_harness_lock(tmp_path: Path) -> None:
    """Проверить, что проверка файла lock возвращает ok при его наличии."""
    result = checks.check_lock(_context(tmp_path, lock={}))

    assert result.status == "ok"


def test_check_agents_md_fails_when_missing(tmp_path: Path) -> None:
    """Проверить, что отсутствие AGENTS.md приводит к ошибке."""
    result = checks.check_agents_md(_context(tmp_path))

    assert result.id == "files.agents_md"
    assert result.status == "fail"
    assert "отсутствует AGENTS.md" in result.message
    # Only `harness init` writes AGENTS.md and it refuses once a lock exists, so the remedy restores
    # the file itself instead of pointing at `harness update`, which never writes it.
    assert result.fix is not None
    assert result.fix.command == "git checkout -- AGENTS.md"


def test_check_agents_md_fails_on_unresolved_template_markers(tmp_path: Path) -> None:
    """Проверить, что наличие неразрешенных маркеров шаблона в AGENTS.md приводит к ошибке."""
    (tmp_path / "AGENTS.md").write_text("# {{project_name}}\n", encoding="utf-8")

    result = checks.check_agents_md(_context(tmp_path))

    assert result.status == "fail"
    assert "нерешённые плейсхолдеры" in result.message


def test_check_agents_md_ok_when_resolved(tmp_path: Path) -> None:
    """Проверить, что корректно заполненный AGENTS.md возвращает статус ok."""
    (tmp_path / "AGENTS.md").write_text("# My Project\n", encoding="utf-8")

    result = checks.check_agents_md(_context(tmp_path))

    assert result.status == "ok"


_RULES_LOCK: dict[str, object] = {
    "capabilities": ["engineering-suite"],
    "seed_files": {
        ".claude/rules/git-delivery.md": None,
        ".claude/rules/karpathy-guidelines.md": None,
        ".harness/instructions/git-workflow.md": None,
    },
}


def _install_rules(repo: Path, *names: str) -> None:
    rules = repo / ".claude" / "rules"
    rules.mkdir(parents=True, exist_ok=True)
    for name in names:
        (rules / name).write_text("# rule\n", encoding="utf-8")


def test_check_agents_md_warns_without_codex_rules_pointer(tmp_path: Path) -> None:
    """Runtime rules are installed but AGENTS.md does not point Codex at them."""
    (tmp_path / "AGENTS.md").write_text(
        "# My Project\n\n```\n.claude/rules/ inside an example\n```\n", encoding="utf-8"
    )

    result = checks.check_agents_md(_context(tmp_path, lock=_RULES_LOCK))

    assert result.id == "files.agents_md"
    assert result.status == "warn"
    assert "Codex" in result.message and "Claude Code" in result.message
    assert ".claude/rules/" in result.message
    assert result.fix is not None
    assert result.fix.command is not None and "diff" in result.fix.command
    assert str(tmp_path) in result.fix.command


def test_check_agents_md_ok_names_both_runtimes_with_rules_pointer(
    tmp_path: Path,
) -> None:
    """With the pointer the ok message separates automatic and explicit rule loading."""
    (tmp_path / "AGENTS.md").write_text(
        "# My Project\n\nRead each file in [.claude/rules/](.claude/rules/).\n",
        encoding="utf-8",
    )

    result = checks.check_agents_md(_context(tmp_path, lock=_RULES_LOCK))

    assert result.status == "ok"
    assert "Claude Code" in result.message and "автоматически" in result.message
    assert "Codex" in result.message and "явно" in result.message


def test_check_agents_md_needs_no_pointer_without_rule_seeds(tmp_path: Path) -> None:
    """A lock without `.claude/rules/` seed entries installs no rules to point at."""
    (tmp_path / "AGENTS.md").write_text("# My Project\n", encoding="utf-8")
    lock: dict[str, object] = {
        "capabilities": ["engineering-suite"],
        "seed_files": {".harness/instructions/x.md": None},
    }

    result = checks.check_agents_md(_context(tmp_path, lock=lock))

    assert result.status == "ok"


def test_check_seed_baseline_fails_on_missing_rule_file(tmp_path: Path) -> None:
    """A rule file recorded in the seed baseline is missing from `.claude/rules/`."""
    _install_rules(tmp_path, "karpathy-guidelines.md")

    result = checks.check_seed_baseline(_context(tmp_path, lock=_RULES_LOCK))

    assert result.id == "files.seed_baseline"
    assert result.status == "fail"
    assert ".claude/rules/git-delivery.md" in result.message
    assert "karpathy-guidelines.md" not in result.message
    assert "Claude Code" in result.message and "Codex" in result.message
    assert result.fix is not None
    assert result.fix.command is not None and "update" in result.fix.command


def test_check_seed_baseline_ok_reports_rule_loading_per_runtime(
    tmp_path: Path,
) -> None:
    """All recorded rules are present: the message separates Claude Code and Codex loading."""
    _install_rules(tmp_path, "git-delivery.md", "karpathy-guidelines.md")

    result = checks.check_seed_baseline(_context(tmp_path, lock=_RULES_LOCK))

    assert result.status == "ok"
    assert "правил .claude/rules/: 2" in result.message
    assert "Claude Code" in result.message and "автоматически" in result.message
    assert "Codex" in result.message and "явно" in result.message


def test_check_discovery_links_fails_when_absent(tmp_path: Path) -> None:
    """Проверить, что отсутствие discovery-ссылок приводит к ошибке."""
    result = checks.check_discovery_links(_context(tmp_path))

    assert result.id == "files.discovery_links"
    assert result.status == "fail"
    assert "неисправна discovery-ссылка" in result.message
    # `harness update` refuses to replace an existing wrong link, so the remedy says to remove it.
    assert result.fix is not None
    assert "удалите" in result.fix.text


def _discovery(repo: Path, target: str) -> None:
    for relative in project_files.DISCOVERY_LINKS:
        path = repo / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.symlink_to(
            project_files.native_link_target(target), target_is_directory=True
        )


@pytest.mark.parametrize("interactive", [None, "core"])
def test_check_discovery_links_follows_the_interactive_profile(
    tmp_path: Path, interactive: str | None
) -> None:
    """Discovery-ссылки исправны, когда ведут на профиль interactive из resolved-файла или на весь набор."""
    (tmp_path / ".harness/skills").mkdir(parents=True)
    (tmp_path / ".harness/skill-profiles/core").mkdir(parents=True)
    (tmp_path / ".harness/skill-profiles.lock.json").write_text(
        json.dumps({"interactive": interactive}), encoding="utf-8"
    )
    target = (
        "../.harness/skills"
        if interactive is None
        else f"../.harness/skill-profiles/{interactive}"
    )
    _discovery(tmp_path, target)

    assert checks.check_discovery_links(_context(tmp_path)).status == "ok"


def test_check_discovery_links_fails_on_a_stale_profile_target(tmp_path: Path) -> None:
    """Ссылка на весь набор при interactive в resolved-файле — неисправна, сообщение называет цель."""
    (tmp_path / ".harness/skills").mkdir(parents=True)
    (tmp_path / ".harness/skill-profiles/core").mkdir(parents=True)
    (tmp_path / ".harness/skill-profiles.lock.json").write_text(
        json.dumps({"interactive": "core"}), encoding="utf-8"
    )
    _discovery(tmp_path, "../.harness/skills")

    result = checks.check_discovery_links(_context(tmp_path))

    assert result.status == "fail"
    assert "-> ../.harness/skill-profiles/core" in result.message


def test_check_project_json_ok_when_absent(tmp_path: Path) -> None:
    """Проверить, что отсутствие опционального project.json возвращает статус ok."""
    result = checks.check_project_json(_context(tmp_path))

    assert result.id == "files.project_json"
    assert result.status == "ok"
    assert "отсутствует" in result.message


def test_check_project_json_fails_on_invalid_shape(tmp_path: Path) -> None:
    """Проверить, что некорректная структура project.json приводит к ошибке."""
    project_json = tmp_path / ".harness" / "project.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text(json.dumps({"language": "de"}), encoding="utf-8")

    result = checks.check_project_json(_context(tmp_path))

    assert result.status == "fail"


def test_check_project_json_ok_when_valid(tmp_path: Path) -> None:
    """Проверить, что валидный project.json возвращает статус ok."""
    project_json = tmp_path / ".harness" / "project.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text(
        json.dumps(
            {
                "language": "ru",
                "base_branch": "main",
                "branch_pattern": "^feature/.+",
                "qa_gate_commands": ["echo test"],
            }
        ),
        encoding="utf-8",
    )

    result = checks.check_project_json(_context(tmp_path))

    assert result.status == "ok"
    assert "корректен" in result.message


_REQUIRED_PROJECT_FIELDS: dict[str, object] = {
    "language": "ru",
    "base_branch": "main",
    "branch_pattern": "^feature/.+",
    "qa_gate_commands": ["echo test"],
}
_GITLAB_TRACKER: dict[str, object] = {
    "type": "gitlab",
    "host": "gitlab.example.test:4443",
    "project": "group/sub/project",
}


def _project_json_with_tracker(repo: Path, tracker: object) -> None:
    """Записать project.json с обязательными полями и заданным полем tracker."""
    project_json = repo / ".harness" / "project.json"
    project_json.parent.mkdir(parents=True, exist_ok=True)
    project_json.write_text(
        json.dumps({**_REQUIRED_PROJECT_FIELDS, "tracker": tracker}), encoding="utf-8"
    )


@pytest.mark.parametrize(
    "tracker",
    [
        _GITLAB_TRACKER,
        {"type": "gitlab", "host": "git.example.test", "project": "group/project.name"},
        {"type": "github", "host": "github.com", "project": "acme/widgets"},
        {"type": "local"},
        {
            "type": "local",
            "host": "git.example.test:4443",
            "project": "group/sub/project",
        },
    ],
)
def test_check_project_json_accepts_a_valid_tracker_field(
    tmp_path: Path, tracker: dict[str, object]
) -> None:
    """Проверить, что корректное поле tracker проходит строгий контракт project.json."""
    _project_json_with_tracker(tmp_path, tracker)

    result = checks.check_project_json(_context(tmp_path))

    assert result.status == "ok", result.message


@pytest.mark.parametrize(
    ("tracker", "expected"),
    [
        (
            {**_GITLAB_TRACKER, "unexpected": True},
            ".harness/project.json tracker has unknown field(s): unexpected",
        ),
        (
            {"host": "gitlab.example.test", "project": "group/project"},
            ".harness/project.json tracker missing required field(s): type",
        ),
        (
            {**_GITLAB_TRACKER, "type": "bitbucket"},
            ".harness/project.json tracker type must be one of: github, gitlab, local",
        ),
        (
            {"type": "gitlab"},
            ".harness/project.json tracker of type gitlab missing field(s): host, project",
        ),
        (
            {**_GITLAB_TRACKER, "host": "https://gitlab.example.test"},
            ".harness/project.json tracker host must be a hostname",
        ),
        (
            {**_GITLAB_TRACKER, "host": "gitlab.example.test/group"},
            ".harness/project.json tracker host must be a hostname",
        ),
        (
            {**_GITLAB_TRACKER, "host": "ci-user@gitlab.example.test"},
            ".harness/project.json tracker host must be a hostname",
        ),
        (
            {**_GITLAB_TRACKER, "host": "gitlab.example.test\n"},
            ".harness/project.json tracker host must be a hostname",
        ),
        (
            {**_GITLAB_TRACKER, "project": "project"},
            ".harness/project.json tracker project must be the full project path",
        ),
        (
            {**_GITLAB_TRACKER, "project": "/group/sub/project"},
            ".harness/project.json tracker project must be the full project path",
        ),
        (
            {**_GITLAB_TRACKER, "project": 42},
            ".harness/project.json tracker project must be the full project path",
        ),
        ("gitlab", ".harness/project.json tracker must be an object"),
    ],
)
def test_check_project_json_rejects_an_invalid_tracker_field(
    tmp_path: Path, tracker: object, expected: str
) -> None:
    """Проверить, что некорректное поле tracker даёт fail с понятным сообщением."""
    _project_json_with_tracker(tmp_path, tracker)

    result = checks.check_project_json(_context(tmp_path))

    assert result.status == "fail"
    assert expected in result.message
    assert "unknown field(s): tracker" not in result.message


def test_tracker_field_problems_never_echo_host_or_project_values() -> None:
    """Проверить, что значения host и project не попадают в сообщения: в них может быть userinfo."""
    problems = project_files.tracker_field_problems(
        {
            "type": "gitlab",
            "host": "ci-user@gitlab.example.test",
            "project": "https://ci-user@gitlab.example.test/group",
        }
    )

    assert len(problems) == 2
    assert not any("ci-user" in problem for problem in problems)


def test_project_schema_tracker_matches_the_validator_contract() -> None:
    """Проверить, что свойство tracker в project.schema.json совпадает с константами валидатора."""
    schema = json.loads(
        _PROJECT_TEMPLATE_DIR.joinpath("project.schema.json").read_text("utf-8")
    )
    tracker = schema["properties"]["tracker"]

    assert tracker["type"] == "object"
    assert tracker["additionalProperties"] is False
    assert tracker["required"] == ["type"]
    assert tuple(tracker["properties"]) == project_files.TRACKER_FIELDS
    assert tuple(tracker["properties"]["type"]["enum"]) == project_files.TRACKER_TYPES
    assert (
        tracker["properties"]["host"]["pattern"] == project_files.TRACKER_HOST_PATTERN
    )
    assert (
        tracker["properties"]["project"]["pattern"]
        == project_files.TRACKER_PROJECT_PATTERN
    )
    assert (
        tuple(tracker["if"]["properties"]["type"]["enum"])
        == project_files.TRACKER_HOSTED_TYPES
    )
    assert tracker["then"] == {"required": ["host", "project"]}
    assert set(schema["properties"]) == project_files.PROJECT_JSON_ALLOWED_FIELDS


_STORY_POINTS: dict[str, object] = {
    "scale": [1, 2, 3, 5],
    "fast_threshold": 3,
    "full_threshold": 5,
    "gray_zone": 4,
}


@pytest.mark.parametrize(
    ("hours", "valid"),
    [
        (None, True),
        ({"1": 1, "3": 4.5, "5": 8}, True),
        ({}, False),
        ({"4": 6}, False),
        ({"3": 0}, False),
        ({"3": True}, False),
        ([1, 2], False),
    ],
)
def test_story_point_hours_map_scale_values_to_positive_hours(
    tmp_path: Path, hours: object, valid: bool
) -> None:
    """`story_points.hours` необязателен; ключи — значения шкалы, значения — часы больше нуля."""
    story_points = dict(_STORY_POINTS)
    if hours is not None:
        story_points["hours"] = hours
    project_json = tmp_path / ".harness" / "project.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text(
        json.dumps({**_REQUIRED_PROJECT_FIELDS, "story_points": story_points}),
        encoding="utf-8",
    )
    problems: list[str] = []

    project_files.validate_project_json(tmp_path, problems)

    expected = (
        []
        if valid
        else [
            ".harness/project.json story_points.hours must map values from scale to positive hours"
        ]
    )
    assert problems == expected


def _render_project_template(values: dict[str, str]) -> str:
    """Отрендерить project.json.tmpl так же, как render() в harness/bin/harness.py."""
    rendered = _PROJECT_TEMPLATE_DIR.joinpath("project.json.tmpl").read_text("utf-8")
    for key, value in values.items():
        rendered = rendered.replace("{{" + key + "}}", value)
    return rendered


@pytest.mark.parametrize(
    ("tracker_field", "expected_tracker"),
    [
        ("", None),
        ('\n  "tracker": ' + json.dumps(_GITLAB_TRACKER) + ",", _GITLAB_TRACKER),
    ],
)
def test_rendered_project_template_passes_the_validator(
    tmp_path: Path, tracker_field: str, expected_tracker: dict[str, object] | None
) -> None:
    """Проверить, что project.json.tmpl, отрендеренный с полем tracker и без него, проходит
    валидатор."""
    rendered = _render_project_template(
        {
            "LANGUAGE": "ru",
            "PR_BASE_BRANCH": "main",
            "BRANCH_PATTERN": "^feature/issue-[0-9]+-.+",
            "QA_GATE_COMMANDS": json.dumps(["echo test"]),
            "TRACKER_FIELD": tracker_field,
            "TEST_FIELDS": "",
        }
    )
    project_json = tmp_path / ".harness" / "project.json"
    project_json.parent.mkdir(parents=True)
    project_json.write_text(rendered, encoding="utf-8")
    problems: list[str] = []

    project_files.validate_project_json(tmp_path, problems)

    assert problems == []
    assert "{{" not in rendered
    assert json.loads(rendered).get("tracker") == expected_tracker


def test_check_orchestration_config_skipped_without_capability(tmp_path: Path) -> None:
    """Проверить, что конфигурация оркестрации пропускается без соответствующей возможности."""
    result = checks.check_orchestration_config(_context(tmp_path))
    assert result.status == "skipped"

    result = checks.check_orchestration_config(
        _context(tmp_path, lock=_NO_CAPABILITY_LOCK)
    )
    assert result.status == "skipped"


def test_check_orchestration_config_fails_without_schema_file(tmp_path: Path) -> None:
    """Проверить, что отсутствие файла схемы конфигурации оркестрации приводит к ошибке."""
    result = checks.check_orchestration_config(
        _context(tmp_path, lock=_ORCHESTRATION_LOCK)
    )

    assert result.id == "files.orchestration_config"
    assert result.status == "fail"


_SHIPPED_HARNESS = Path(__file__).resolve().parents[2] / "harness"


def _example_orchestration_config() -> dict[str, object]:
    """Поставляемый пример конфига оркестрации."""
    data: dict[str, object] = json.loads(
        (_SHIPPED_HARNESS / "orchestration.example.json").read_text(encoding="utf-8")
    )
    return data


def _orchestration_repo(tmp_path: Path, config: dict[str, object]) -> Path:
    """Репозиторий с установленной схемой, ролями и заданным конфигом оркестрации."""
    shipped = _SHIPPED_HARNESS / "orchestration"
    installed = tmp_path / ".harness" / "orchestration"
    (installed / "roles").mkdir(parents=True)
    (installed / "orchestration.schema.json").write_bytes(
        (shipped / "orchestration.schema.json").read_bytes()
    )
    for role in (shipped / "roles").glob("*.md"):
        (installed / "roles" / role.name).write_bytes(role.read_bytes())
    (tmp_path / ".harness" / "orchestration.json").write_text(
        json.dumps(config), encoding="utf-8"
    )
    return tmp_path


def test_check_orchestration_config_names_an_invalid_verification_profile(
    tmp_path: Path,
) -> None:
    """Невалидный профиль проверок даёт fail с именем ключа verification_profiles."""
    repo = _orchestration_repo(
        tmp_path,
        {
            **_example_orchestration_config(),
            "verification_profiles": [{"paths": [], "developer": []}],
        },
    )

    result = checks.check_orchestration_config(_context(repo, lock=_ORCHESTRATION_LOCK))

    assert result.status == "fail"
    assert "verification_profiles[0]" in result.message


def test_check_orchestration_config_accepts_the_example_profiles(
    tmp_path: Path,
) -> None:
    """Пример конфига с профилем проверок проходит health."""
    repo = _orchestration_repo(tmp_path, _example_orchestration_config())

    result = checks.check_orchestration_config(_context(repo, lock=_ORCHESTRATION_LOCK))

    assert result.status == "ok", result.message


def test_check_skill_snapshot_skipped_without_lock(tmp_path: Path) -> None:
    """Проверить, что проверка снепшота навыков пропускается при отсутствии lock-файла."""
    result = checks.check_skill_snapshot(_context(tmp_path))

    assert result.id == "files.skill_snapshot"
    assert result.status == "skipped"


def test_check_skill_snapshot_skipped_without_injected_snapshot_diff(
    tmp_path: Path,
) -> None:
    """Проверить, что проверка снепшота навыков пропускается без функции snapshot_diff."""
    result = checks.check_skill_snapshot(_context(tmp_path, lock={}))

    assert result.id == "files.skill_snapshot"
    assert result.status == "skipped"
    assert "харнесс-пакетировщика" in result.message


def test_check_skill_snapshot_uses_the_injected_snapshot_diff(tmp_path: Path) -> None:
    """Проверить, что проверка снепшота навыков использует переданную функцию snapshot_diff."""
    context = HealthContext(
        repo=tmp_path,
        lock={},
        online=False,
        snapshot_diff=lambda _repo: {"state": "drift"},
    )

    result = checks.check_skill_snapshot(context)

    assert result.status == "fail"

    context = HealthContext(
        repo=tmp_path,
        lock={},
        online=False,
        snapshot_diff=lambda _repo: {"state": "clean"},
    )

    result = checks.check_skill_snapshot(context)

    assert result.status == "ok"


def test_check_skill_registry_skipped_without_lock(tmp_path: Path) -> None:
    """Проверить, что проверка реестра навыков пропускается без lock-файла."""
    result = checks.check_skill_registry(_context(tmp_path))

    assert result.id == "files.skill_registry"
    assert result.status == "skipped"


def test_check_skill_registry_fails_on_missing_skill_root(tmp_path: Path) -> None:
    """Проверить, что отсутствие корневого каталога навыков приводит к ошибке реестра."""
    result = checks.check_skill_registry(_context(tmp_path, lock={}))

    assert result.status == "fail"


def test_check_overlay_locks_skipped_without_lock(tmp_path: Path) -> None:
    """Проверить, что проверка overlay-lock файлов пропускается без lock-файла."""
    result = checks.check_overlay_locks(_context(tmp_path))

    assert result.id == "files.overlay_locks"
    assert result.status == "skipped"


def test_check_overlay_locks_fails_on_missing_skill_root(tmp_path: Path) -> None:
    """Проверить, что отсутствие каталога навыков приводит к ошибке проверки оверлеев."""
    result = checks.check_overlay_locks(_context(tmp_path, lock={}))

    assert result.status == "fail"


def test_check_overlay_locks_ignores_standards_local_lock(tmp_path: Path) -> None:
    """Проверить, что files.overlay_locks пропускает standards-local.lock без ошибки."""
    (tmp_path / ".harness/skills").mkdir(parents=True)
    overlays = tmp_path / ".harness/overlays"
    overlays.mkdir(parents=True)
    (overlays / "standards-local.lock").write_text(
        json.dumps(
            {
                "schema": 1,
                "overlay_id": "standards-local",
                "source": {"type": "project-local"},
                "standards": [],
            }
        ),
        encoding="utf-8",
    )

    result = checks.check_overlay_locks(_context(tmp_path, lock={"files": {}}))

    assert result.id == "files.overlay_locks"
    assert result.status == "ok"


def test_check_integrations_skipped_without_lock(tmp_path: Path) -> None:
    """Проверить, что проверка интеграций пропускается без lock-файла."""
    result = checks.check_integrations(_context(tmp_path))

    assert result.id == "files.integrations"
    assert result.status == "skipped"


def test_check_integrations_ok_with_no_integrations(tmp_path: Path) -> None:
    """Проверить, что отсутствие интеграций при наличии lock-файла возвращает статус ok."""
    result = checks.check_integrations(_context(tmp_path, lock={}))

    assert result.status == "ok"


def test_check_verification_routing_skipped_without_capability(tmp_path: Path) -> None:
    """Проверить, что маршрутизация верификации пропускается без возможности оркестрации."""
    result = checks.check_verification_routing(_context(tmp_path))

    assert result.id == "files.verification_routing"
    assert result.status == "skipped"


def test_check_verification_routing_skipped_without_config_file(tmp_path: Path) -> None:
    """Проверить, что маршрутизация верификации пропускается при отсутствии orchestration.json."""
    result = checks.check_verification_routing(
        _context(tmp_path, lock=_ORCHESTRATION_LOCK)
    )

    assert result.status == "skipped"
    assert "orchestration.json" in result.message


def test_check_verification_routing_ok_when_developer_commands_set(
    tmp_path: Path,
) -> None:
    """Проверить, что маршрутизация верификации возвращает ok при заданных командах разработчика."""
    config = tmp_path / ".harness" / "orchestration.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps(
            {
                "verification_commands": ["python scripts/verify.py"],
                "developer_verification_commands": ["python -m pytest tests/unit"],
            }
        ),
        encoding="utf-8",
    )

    result = checks.check_verification_routing(
        _context(tmp_path, lock=_ORCHESTRATION_LOCK)
    )

    assert result.status == "ok"


def test_check_verification_routing_warns_without_developer_commands(
    tmp_path: Path,
) -> None:
    """Проверить, что маршрутизация верификации выдает предупреждение без команд разработчика."""
    config = tmp_path / ".harness" / "orchestration.json"
    config.parent.mkdir(parents=True)
    config.write_text(
        json.dumps({"verification_commands": ["python scripts/verify.py"]}),
        encoding="utf-8",
    )

    result = checks.check_verification_routing(
        _context(tmp_path, lock=_ORCHESTRATION_LOCK)
    )

    assert result.status == "warn"
    assert result.fix is not None


def test_validate_project_data_rejects_empty_qa_command_and_non_finite_story_point_hours() -> (
    None
):
    base = {
        "language": "ru",
        "base_branch": "main",
        "branch_pattern": "^feature/issue-[0-9]+-.+",
        "qa_gate_commands": ["pytest -q"],
    }
    problems: list[str] = []
    project_files.validate_project_data(
        {**base, "qa_gate_commands": ["pytest -q", ""]}, problems
    )
    assert any("qa_gate_commands" in p for p in problems)

    for bad_hours in (float("nan"), float("inf"), float("-inf")):
        sp_problems: list[str] = []
        project_files.validate_project_data(
            {
                **base,
                "story_points": {
                    "scale": [1, 2, 3],
                    "fast_threshold": 1,
                    "full_threshold": 3,
                    "gray_zone": 2,
                    "hours": {"1": bad_hours},
                },
            },
            sp_problems,
        )
        assert any("story_points.hours" in p for p in sp_problems)


_FLOW_CONFIG: dict[str, object] = {
    "version": 1,
    "default_flow": "standard",
    "flows": {
        "standard": {
            "start": "developer",
            "stages": {"developer": {"kind": "role", "role": "developer", "on": {"completed": "end"}}},
        }
    },
}


def _flow_repo(repo: Path, config: object, *, roles: bool = True) -> Path:
    (repo / ".harness").mkdir(parents=True, exist_ok=True)
    (repo / ".harness/flows.json").write_text(json.dumps(config), encoding="utf-8")
    if roles:
        roles_dir = repo / ".harness/orchestration/roles"
        roles_dir.mkdir(parents=True)
        (roles_dir / "developer.md").write_text("# developer\n", encoding="utf-8")
    return repo


def test_check_flows_ok_without_the_file_keeps_the_builtin_pipeline(tmp_path: Path) -> None:
    result = checks.check_flows(_context(tmp_path, lock=_NO_CAPABILITY_LOCK))

    assert (result.id, result.group, result.status) == ("files.flows", "files", "ok")
    assert "встроенный pipeline" in result.message


def test_check_flows_ok_on_a_valid_file(tmp_path: Path) -> None:
    repo = _flow_repo(tmp_path, _FLOW_CONFIG)

    result = checks.check_flows(_context(repo, lock=_ORCHESTRATION_LOCK))

    assert result.status == "ok"
    assert "standard" in result.message


def test_check_flows_validates_the_builtin_default_against_the_roles(tmp_path: Path) -> None:
    repo = _flow_repo(tmp_path, {**_FLOW_CONFIG, "default_flow": "builtin-backend"})
    roles_dir = repo / ".harness/orchestration/roles"
    for role in ("architect", "code-review"):
        (roles_dir / f"{role}.md").write_text(f"# {role}\n", encoding="utf-8")

    missing = checks.check_flows(_context(repo, lock=_ORCHESTRATION_LOCK))
    assert missing.status == "fail"
    assert "unknown role 'qa'" in missing.message

    (roles_dir / "qa.md").write_text("# qa\n", encoding="utf-8")
    result = checks.check_flows(_context(repo, lock=_ORCHESTRATION_LOCK))
    assert result.status == "ok"
    assert "builtin-backend" in result.message


def test_check_flows_fails_on_an_invalid_file(tmp_path: Path) -> None:
    repo = _flow_repo(tmp_path, {**_FLOW_CONFIG, "default_flow": "nightly"})

    result = checks.check_flows(_context(repo, lock=_ORCHESTRATION_LOCK))

    assert result.status == "fail"
    assert "default_flow: unknown flow 'nightly'" in result.message
    assert result.fix is not None and ".harness/flows.json" in result.fix.text


def test_check_flows_fails_without_role_manifests(tmp_path: Path) -> None:
    repo = _flow_repo(tmp_path, _FLOW_CONFIG, roles=False)

    result = checks.check_flows(_context(repo, lock=_NO_CAPABILITY_LOCK))

    assert result.status == "fail"
    assert "backend-orchestration" in result.message


def test_check_flows_is_registered_after_the_context_budget() -> None:
    from harness.health import registry

    ids = [check_id for check_id, _ in registry.REGISTRY]
    assert ids[ids.index("files.context_budget") + 1] == "files.flows"


def test_check_flows_validates_project_role_required_resources_and_collisions(
    tmp_path: Path,
) -> None:
    project_roles = tmp_path / ".harness/roles"
    project_roles.mkdir(parents=True)
    (project_roles / "auditor.md").write_text(
        "---\nname: auditor\nmode: read-only\ntools:\n  - Read\nrequired_resources:\n  - skill:sec\n---\n",
        encoding="utf-8",
    )
    repo = _flow_repo(
        tmp_path,
        {
            "version": 1,
            "default_flow": "main",
            "flows": {
                "main": {
                    "start": "audit",
                    "stages": {"audit": {"kind": "role", "role": "auditor", "on": {"completed": "end"}}},
                }
            },
        },
    )
    result = checks.check_flows(_context(repo, lock=_ORCHESTRATION_LOCK))
    assert result.status == "fail"
    assert "requires a profile" in result.message

    (project_roles / "developer.md").write_text(
        "---\nname: developer\nmode: read-only\ntools:\n  - Read\n---\n",
        encoding="utf-8",
    )
    result = checks.check_flows(_context(repo, lock=_ORCHESTRATION_LOCK))
    assert result.status == "fail"
    assert "collides with built-in" in result.message


# --- files.worktree_profile (#1167) ------------------------------------------------------------


@pytest.fixture
def profile_checkouts(tmp_path: Path) -> tuple[Path, Path]:
    if os.name == "nt":
        pytest.skip("POSIX symlinks without Developer Mode")
    return make_profile_checkouts(tmp_path)


def _apply(checkouts: tuple[Path, Path]) -> Path:
    main, worktree = checkouts
    worktree_profiles.apply_profile(main, worktree, "full")
    return worktree


def test_check_worktree_profile_skips_without_a_profile(
    profile_checkouts: tuple[Path, Path],
) -> None:
    main, worktree = profile_checkouts
    for repo in (main, worktree):
        result = checks.check_worktree_profile(_context(repo))
        assert result.id == "files.worktree_profile"
        assert result.status == "skipped"
        assert "полный набор" in result.message


def test_check_worktree_profile_ok_for_a_settled_profile(
    profile_checkouts: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    (home / ".claude/skills").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    worktree = _apply(profile_checkouts)

    result = checks.check_worktree_profile(_context(worktree))

    assert result.status == "ok"
    assert "full" in result.message
    assert "~/.claude/skills (claude) — есть" in result.message
    assert "~/.agents/skills (codex, gemini) — нет" in result.message
    assert "не изолирует" in result.message
    assert "изоляция не гарантирована для runtime claude" in result.message


def test_check_worktree_profile_warns_on_user_entries(
    profile_checkouts: tuple[Path, Path],
) -> None:
    worktree = _apply(profile_checkouts)
    (worktree / ".claude/rules/seed.md").write_text("# User rule\n", encoding="utf-8")

    result = checks.check_worktree_profile(_context(worktree))

    assert result.status == "warn"
    assert ".claude/rules/seed.md" in result.message
    assert result.fix is not None and result.fix.command is None


def test_check_worktree_profile_fails_on_damage_with_a_reapply_command(
    profile_checkouts: tuple[Path, Path],
) -> None:
    main, _ = profile_checkouts
    worktree = _apply(profile_checkouts)
    (worktree / ".claude/skills/alpha").unlink()

    result = checks.check_worktree_profile(_context(worktree))

    assert result.status == "fail"
    assert ".claude/skills/alpha" in result.message
    assert result.fix is not None and result.fix.command is not None
    assert "worktree-profile" in result.fix.command
    assert str(main) in result.fix.command and "--profile full" in result.fix.command


def test_check_worktree_profile_fails_on_an_interrupted_switch(
    profile_checkouts: tuple[Path, Path],
) -> None:
    worktree = _apply(profile_checkouts)
    git_dir = worktree_profile_lock.git_dir(worktree)
    assert git_dir is not None
    (git_dir / worktree_profile_lock.JOURNAL_NAME).write_text("{}", encoding="utf-8")

    result = checks.check_worktree_profile(_context(worktree))

    assert result.status == "fail"
    assert result.fix is not None and result.fix.command is not None
    assert result.fix.command.endswith("--recover")


def test_check_worktree_profile_fails_on_an_unreadable_manifest(
    profile_checkouts: tuple[Path, Path],
) -> None:
    worktree = _apply(profile_checkouts)
    git_dir = worktree_profile_lock.git_dir(worktree)
    assert git_dir is not None
    (git_dir / worktree_profile_lock.MANIFEST_NAME).write_text("[", encoding="utf-8")

    result = checks.check_worktree_profile(_context(worktree))

    assert result.status == "fail"
    assert result.fix is not None and result.fix.command is None


def test_check_discovery_links_accepts_profile_roots(
    profile_checkouts: tuple[Path, Path],
) -> None:
    worktree = _apply(profile_checkouts)

    result = checks.check_discovery_links(_context(worktree))

    assert result.status == "ok", result.message
    assert "files.worktree_profile" in result.message


def test_check_discovery_links_still_fails_in_a_worktree_without_a_profile(
    profile_checkouts: tuple[Path, Path],
) -> None:
    _, worktree = profile_checkouts

    assert checks.check_discovery_links(_context(worktree)).status == "fail"
