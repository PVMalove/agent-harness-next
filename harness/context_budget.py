"""Оценка стартового контекста по runtime и профилям скиллов (ADR 0044 §5, A3, R15, R16).

Один расчёт для `harness context-budget` и проверки `files.context_budget`. Для каждого runtime,
у которого `runtime_contract.py` задаёт `start_context`, считаются источники проекта: файл
инструкций (у Claude Code — с раскрытыми `@`-импортами), `.claude/rules/*.md`, метаданные скиллов
(`name: description`; скрытый явный вызов даёт 0, если runtime это скрытие подтверждает) и
описания субагентов. Ячейки: полный набор скиллов и, при корректной `.harness/skill-profiles.json`,
профили `interactive`, `worker.default` и `worker.roles.<роль>`.

Модуль ничего не пишет, не ходит в сеть и не читает окружение: домашний каталог передаёт вызывающий.
Импортирует только stdlib, `harness.token_estimator`, `harness.skill_profiles` и модули
`harness.health`, поэтому ставится в проект ресурсом engineering-suite рядом с `.harness/health/`.
Оценка — верхняя граница по калиброванному оценщику, а не биллинг провайдера.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from harness import skill_profiles
from harness.health.project_files import frontmatter_metadata
from harness.health.runtime_contract import (
    CODEX_INVOCATION,
    FRONTMATTER_INVOCATION,
    NATIVE_ADAPTERS,
    NativeAdapter,
    StartContext,
)
from harness.json_types import JsonObject
from harness.token_estimator import (
    TOKEN_ESTIMATOR_VERSION,
    estimate_tokens,
    estimate_tokens_for_counts,
    utf8_byte_counts,
)

SCHEMA = 1
MAX_IMPORT_DEPTH = 5
SKILLS_REL = Path(".harness/skills")
FULL = "full"
_IMPORT = re.compile(r"(?<!\w)@(\S+)")
_INLINE_CODE = re.compile(r"`[^`]*`")
_TRAILING = ".,;:)"
_HIDDEN_FRONTMATTER = re.compile(r"^disable-model-invocation:\s*true\s*$", re.MULTILINE)
_IMPLICIT_OFF = re.compile(r"^\s+allow_implicit_invocation:\s*false\s*$")


@dataclass(frozen=True)
class Source:
    """Один источник стартового контекста: вид, repo-relative путь и оценка токенов."""

    kind: str
    path: str
    tokens: int
    hidden: bool = False


@dataclass(frozen=True)
class Cell:
    """Ячейка runtime × набор скиллов: источники, порог бюджета (или None)."""

    runtime: str
    scope: str
    profile: str | None
    sources: tuple[Source, ...]
    budget_tokens: int | None

    @property
    def total_tokens(self) -> int:
        return sum(source.tokens for source in self.sources)

    def largest(self, count: int = 3) -> tuple[Source, ...]:
        """Крупнейшие источники: по убыванию токенов, при равенстве — по пути."""
        ranked = sorted(self.sources, key=lambda source: (-source.tokens, source.path))
        return tuple(ranked[:count])

    def label(self) -> str:
        """Подпись ячейки для health: `claude/full`, `codex/interactive (профиль core)`."""
        suffix = f" (профиль {self.profile})" if self.profile else ""
        return f"{self.runtime}/{self.scope}{suffix}"


@dataclass(frozen=True)
class Outside:
    """Источники вне проекта (глобальный профиль пользователя); в итог ячеек не входят."""

    runtime: str
    paths: tuple[str, ...]
    tokens: int | None


@dataclass(frozen=True)
class Measurement:
    """Итог расчёта: ячейки, строки «вне проекта», окно и проблемы конфигурации профилей."""

    cells: tuple[Cell, ...]
    outside: tuple[Outside, ...]
    context_window_tokens: int | None
    config_problems: tuple[str, ...]


def _file_tokens(path: Path) -> int:
    return estimate_tokens_for_counts(*utf8_byte_counts(path.read_bytes()))


def _metadata_tokens(path: Path) -> int:
    """`name: description` из frontmatter; без корректного frontmatter — весь файл (верхняя граница)."""
    try:
        name, description = frontmatter_metadata(path)
    except (ValueError, UnicodeDecodeError):
        return _file_tokens(path)
    return estimate_tokens(f"{name}: {description}")


def _frontmatter(text: str) -> str:
    if not text.startswith("---\n"):
        return ""
    sections = text.split("---", 2)
    return sections[1] if len(sections) == 3 else ""


def _codex_hidden(skill_dir: Path) -> bool:
    try:
        lines = (
            (skill_dir / "agents" / "openai.yaml")
            .read_text(encoding="utf-8")
            .splitlines()
        )
    except (OSError, UnicodeDecodeError):
        return False
    in_policy = False
    for line in lines:
        if line and not line[0].isspace():
            in_policy = line.rstrip() == "policy:"
        elif in_policy and _IMPLICIT_OFF.match(line):
            return True
    return False


def _hidden(adapter: NativeAdapter, skill_dir: Path) -> bool:
    if not adapter.invocation_hides_metadata:
        return False
    if adapter.invocation_policy == FRONTMATTER_INVOCATION:
        try:
            text = (skill_dir / "SKILL.md").read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return False
        return bool(_HIDDEN_FRONTMATTER.search(_frontmatter(text)))
    if adapter.invocation_policy == CODEX_INVOCATION:
        return _codex_hidden(skill_dir)
    return False


def _skill_source(adapter: NativeAdapter, skill_dir: Path, path: str) -> Source | None:
    try:
        if _hidden(adapter, skill_dir):
            return Source("skill", path, 0, hidden=True)
        return Source("skill", path, _metadata_tokens(skill_dir / "SKILL.md"))
    except OSError:
        return None


def _import_targets(text: str) -> list[str]:
    targets: list[str] = []
    fenced = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            continue
        for raw in _IMPORT.findall(_INLINE_CODE.sub("", line)):
            target = raw.rstrip(_TRAILING)
            if target:
                targets.append(target)
    return targets


def _inside(repo: Path, path: Path) -> str | None:
    try:
        return path.resolve().relative_to(repo).as_posix()
    except (OSError, ValueError):
        return None


def _imports(repo: Path, root: Path) -> list[Source]:
    """Раскрыть `@`-импорты Claude Code в глубину до `MAX_IMPORT_DEPTH`, каждый файл один раз."""
    visited = {_inside(repo, root)}
    found: list[Source] = []

    def walk(path: Path, depth: int) -> None:
        if depth > MAX_IMPORT_DEPTH:
            return
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return
        for target in _import_targets(text):
            if target.startswith("~"):
                continue
            candidate = path.parent / target
            relative = _inside(repo, candidate)
            if relative is None or relative in visited or not candidate.is_file():
                continue
            visited.add(relative)
            try:
                found.append(Source("import", relative, _file_tokens(candidate)))
            except OSError:
                continue
            walk(candidate, depth + 1)

    walk(root, 1)
    return found


def _optional_file(kind: str, repo: Path, relative: str) -> list[Source]:
    path = repo / relative
    try:
        return [Source(kind, relative, _file_tokens(path))] if path.is_file() else []
    except OSError:
        return []


def _markdown_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.glob("*.md") if path.is_file())


def _project_sources(
    repo: Path, start: StartContext
) -> tuple[list[Source], list[Source]]:
    """Источники ячейки без скиллов: (инструкции, импорты и правила; описания субагентов)."""
    head = _optional_file("instructions", repo, start.instructions)
    if head and start.expand_imports:
        head.extend(_imports(repo, repo / start.instructions))
    for path in _markdown_files(repo / start.rules_dir):
        try:
            head.append(
                Source("rule", path.relative_to(repo).as_posix(), _file_tokens(path))
            )
        except OSError:
            continue
    agents: list[Source] = []
    if start.agents_dir is not None:
        for path in _markdown_files(repo / start.agents_dir):
            try:
                tokens = _metadata_tokens(path)
            except OSError:
                continue
            agents.append(Source("agent", path.relative_to(repo).as_posix(), tokens))
    return head, agents


def _installed_skills(repo: Path) -> list[str]:
    root = repo / SKILLS_REL
    if not root.is_dir():
        return []
    return [
        path.name
        for path in sorted(root.iterdir())
        if path.is_dir() and (path / "SKILL.md").is_file()
    ]


def _skill_sources(
    repo: Path, adapter: NativeAdapter, names: list[str]
) -> list[Source]:
    sources: list[Source] = []
    for name in names:
        source = _skill_source(
            adapter,
            repo / SKILLS_REL / name,
            (SKILLS_REL / name / "SKILL.md").as_posix(),
        )
        if source is not None:
            sources.append(source)
    return sources


@dataclass(frozen=True)
class _Config:
    scopes: tuple[tuple[str, str], ...]
    profile_skills: dict[str, list[str]]
    total_budget: int | None
    profile_budgets: dict[str, int]
    window: int | None
    problems: tuple[str, ...]


def _positive(value: object) -> int | None:
    return (
        value
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1
        else None
    )


def _config(repo: Path, orchestration_enabled: bool) -> _Config:
    empty = _Config((), {}, None, {}, None, ())
    resolution = skill_profiles.check(repo, orchestration_enabled=orchestration_enabled)
    if resolution is None:
        return empty
    if resolution.errors:
        return _Config((), {}, None, {}, None, resolution.errors)
    config, _ = skill_profiles.load_config(repo)
    config = config or {}
    resolved = resolution.resolved
    profile_skills = {
        name: [str(skill["name"]) for skill in profile["skills"]]
        for name, profile in (resolved.get("profiles") or {}).items()
    }
    scopes: list[tuple[str, str]] = []
    interactive = resolved.get("interactive")
    if isinstance(interactive, str):
        scopes.append(("interactive", interactive))
    worker = resolved.get("worker")
    if isinstance(worker, dict):
        default = worker.get("default")
        if isinstance(default, str):
            scopes.append(("worker.default", default))
        roles = worker.get("roles") or {}
        scopes.extend(
            (f"worker.roles.{role}", str(roles[role])) for role in sorted(roles)
        )
    raw_budget = config.get("budget")
    budget: JsonObject = raw_budget if isinstance(raw_budget, dict) else {}
    raw_limits = budget.get("profiles")
    limits: JsonObject = raw_limits if isinstance(raw_limits, dict) else {}
    return _Config(
        scopes=tuple(scopes),
        profile_skills=profile_skills,
        total_budget=_positive(budget.get("total_tokens")),
        profile_budgets={
            name: limit
            for name, limit in limits.items()
            if _positive(limit) is not None
        },
        window=_positive(config.get("context_window_tokens")),
        problems=(),
    )


def _outside(adapter: NativeAdapter, home: Path | None) -> Outside:
    paths = (
        adapter.start_context.outside_context_paths
        if adapter.start_context is not None
        else ()
    )
    if home is None:
        return Outside(adapter.runtime, paths, None)
    tokens = 0
    try:
        for shown in paths:
            path = home / shown.removeprefix("~/")
            if path.name == "skills":
                for skill_dir in sorted(path.iterdir()) if path.is_dir() else []:
                    if skill_dir.is_dir() and (skill_dir / "SKILL.md").is_file():
                        source = _skill_source(adapter, skill_dir, skill_dir.name)
                        tokens += source.tokens if source is not None else 0
            elif path.is_file():
                tokens += _file_tokens(path)
    except OSError:
        return Outside(adapter.runtime, paths, None)
    return Outside(adapter.runtime, paths, tokens)


def measure(
    repo: Path, *, orchestration_enabled: bool, home: Path | None
) -> Measurement:
    """Оценить стартовый контекст проекта `repo` по runtime и профилям; ничего не пишет."""
    repo = repo.resolve()
    config = _config(repo, orchestration_enabled)
    installed = _installed_skills(repo)
    cells: list[Cell] = []
    outside: list[Outside] = []
    for adapter in NATIVE_ADAPTERS:
        if adapter.start_context is None:
            continue
        head, agents = _project_sources(repo, adapter.start_context)
        cells.append(
            Cell(
                adapter.runtime,
                FULL,
                None,
                (*head, *_skill_sources(repo, adapter, installed), *agents),
                config.total_budget,
            )
        )
        for scope, profile in config.scopes:
            skills = _skill_sources(
                repo, adapter, config.profile_skills.get(profile, [])
            )
            cells.append(
                Cell(
                    adapter.runtime,
                    scope,
                    profile,
                    (*head, *skills, *agents),
                    config.profile_budgets.get(profile, config.total_budget),
                )
            )
        outside.append(_outside(adapter, home))
    return Measurement(tuple(cells), tuple(outside), config.window, config.problems)


def over_budget(measurement: Measurement) -> tuple[Cell, ...]:
    """Ячейки, чей итог превышает их порог."""
    return tuple(
        cell
        for cell in measurement.cells
        if cell.budget_tokens is not None and cell.total_tokens > cell.budget_tokens
    )


def _share(total: int, window: int | None) -> float | None:
    return None if window is None else round(total * 100 / window, 1)


def to_json(measurement: Measurement) -> JsonObject:
    """JSON того же состава, что текстовая таблица."""
    return {
        "schema": SCHEMA,
        "token_estimator_version": TOKEN_ESTIMATOR_VERSION,
        "context_window_tokens": measurement.context_window_tokens,
        "config_problems": list(measurement.config_problems),
        "cells": [
            {
                "runtime": cell.runtime,
                "scope": cell.scope,
                "profile": cell.profile,
                "budget_tokens": cell.budget_tokens,
                "total_tokens": cell.total_tokens,
                "window_share_percent": _share(
                    cell.total_tokens, measurement.context_window_tokens
                ),
                "sources": [
                    {
                        "kind": source.kind,
                        "path": source.path,
                        "tokens": source.tokens,
                        "hidden": source.hidden,
                    }
                    for source in cell.sources
                ],
            }
            for cell in measurement.cells
        ],
        "outside_project": [
            {
                "runtime": item.runtime,
                "paths": list(item.paths),
                "tokens": item.tokens,
                "status": "not_measured" if item.tokens is None else "measured",
            }
            for item in measurement.outside
        ],
        "mcp": {"status": "not_measured"},
    }


def render_text(measurement: Measurement) -> str:
    """Текстовая таблица «источник — оценка» для `harness context-budget`."""
    window = measurement.context_window_tokens
    lines = [
        f"Оценка стартового контекста (оценщик {TOKEN_ESTIMATOR_VERSION}, "
        "токены оценки, не биллинг провайдера)",
        f"Окно контекста: {window if window is not None else 'не задано'}",
    ]
    if measurement.config_problems:
        lines.append(
            "Предупреждение: .harness/skill-profiles.json некорректен, профили и бюджет "
            "не учтены: " + "; ".join(measurement.config_problems)
        )
    for cell in measurement.cells:
        title = f"{cell.runtime} · {cell.scope}"
        if cell.profile:
            title += f" [профиль {cell.profile}]"
        lines.extend(["", title])
        for source in cell.sources:
            value = "0 (скрыт)" if source.hidden else str(source.tokens)
            lines.append(f"  {source.path} — {value}")
        total = f"  итого {cell.total_tokens}"
        if cell.budget_tokens is not None:
            total += f", бюджет {cell.budget_tokens}"
        share = _share(cell.total_tokens, window)
        if share is not None:
            total += f", {share}% окна"
        lines.append(total)
    lines.extend(["", "вне проекта (в итог не входит)"])
    for item in measurement.outside:
        value = "не измерено" if item.tokens is None else str(item.tokens)
        lines.append(f"  {item.runtime}: {', '.join(item.paths)} — {value}")
    lines.append("MCP: не измерено")
    return "\n".join(lines) + "\n"
