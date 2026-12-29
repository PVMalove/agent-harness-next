"""VerificationPlan: стадии проверки роли по ImpactSet (ADR 0023, разделы 1 и 2).

План строится при ``dispatch propose`` из замороженной политики ``verification_plan_policy`` и
ImpactSet кандидата. Стадия pytest получает выбор ``focused`` по затронутым тестам или ``full``,
если влияние неизвестно либо роль — QA. Модуль только строит данные и их digest; исполняет план
другой компонент.
"""

from __future__ import annotations

import hashlib
import json
import platform
import shlex
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import cast

from harness.fmea.ids import FmeaId
from harness.repo_map.backend import ParserBackend
from harness.repo_map.change_impact import (
    UNKNOWN_AMBIGUOUS_IMPORT,
    UNKNOWN_DYNAMIC_IMPORT,
    UNKNOWN_GRAPH_DEGRADED,
    UNKNOWN_OUTSIDE_GRAPH,
    UNKNOWN_PARSE_FAILED,
    UNKNOWN_REMOVED_REFERENCED,
    UNKNOWN_UNRESOLVED_IMPORT,
    UNKNOWN_UNSEEN_IMPORTER,
    CargoTarget,
    ImpactSet,
    TicketDiffSelection,
    TicketImpactSelection,
    compute_change_impact,
    pytest_testpaths,
    ticket_diff_selection,
    ticket_impact_selection,
    under_testpaths,
)
from harness.repo_map.git_source import blob_contents
from harness.repo_map.policy import RepoMapPolicy

from . import operational_guards
from .core.constants import (
    EXPECTED_FILES_SOURCE,
    MUTATION_QA_ROLE,
    VERIFICATION_PLAN_SELECTIONS,
    VERIFICATION_STAGE_KINDS,
)
from .core.utils import CoordinatorError, JsonObject

# Роли, для которых строится план. Первый developer получает план только по ожидаемому diff
# (``build_expected_plan``), остальные — по diff кандидата.
PLAN_ROLES = ("developer", "code-review", "qa")
PYTEST_KIND = "pytest"
MUTATION_KIND = "mutation"
MUTATION_STAGE_ID = "mutation-1"
CHANGED_FILES = "changed-files"
# The reasons that hide a related test from the import graph: a mutation run then takes every test,
# because a hidden covering test would count as ``no_coverage``. The other reasons name changes that
# hide no test of the mutated modules.
_TESTS_HIDDEN = frozenset(
    {
        UNKNOWN_AMBIGUOUS_IMPORT,
        UNKNOWN_DYNAMIC_IMPORT,
        UNKNOWN_GRAPH_DEGRADED,
        UNKNOWN_OUTSIDE_GRAPH,
        UNKNOWN_PARSE_FAILED,
        UNKNOWN_REMOVED_REFERENCED,
        UNKNOWN_UNRESOLVED_IMPORT,
        UNKNOWN_UNSEEN_IMPORTER,
    }
)
IMPACT_NOT_COVERED = "impact_not_covered"
TICKET_DIFF = "ticket-diff"
# The selection of a bugfix batch QA: the ticket diff tests plus the ChangeImpact tests (#1539).
TICKET_IMPACT = "ticket-impact"
# Why a ticket-diff pytest stage has no command; the id QA evidence records for it as well.
NO_TESTS_IN_DIFF = "no-tests-in-diff"
# The target prefix under which the ticket-diff selection applies (ADR 0023, section 7).
TICKET_DIFF_REF_PREFIX = "integration/"
# Таймаут одной git-команды при чтении манифестов окружения.
_GIT_TIMEOUT_SECONDS = 60


def environment_fingerprint(
    repo: Path, commit: str, runtime_images: Mapping[str, str | None] | None = None
) -> str:
    """sha256 окружения проверки: интерпретатор, ``uv.lock``, секции ``[tool.*]`` и образы.

    Манифесты читаются из коммита, а не из рабочего дерева. Отсутствующий файл даёт пустой вклад.
    ``runtime_images`` — digest образов docker-dispatch из brief; без образа (native-запуск) ключ
    не входит в хеш, и fingerprint совпадает с прежним (ADR 0023, раздел 2).
    """
    files = blob_contents(
        repo, commit, ["uv.lock", "pyproject.toml"], _GIT_TIMEOUT_SECONDS
    )
    return fingerprint_of(files["uv.lock"], files["pyproject.toml"], runtime_images)


def fingerprint_of(
    lock: bytes | None,
    pyproject: bytes | None,
    runtime_images: Mapping[str, str | None] | None = None,
) -> str:
    """The fingerprint of already read manifests: the same digest for a commit and a worktree.

    ``environment_fingerprint`` reads the manifests from a commit; a verification run in a worktree
    reads its own files and gets the same digest for the same contents.
    """
    tool: object = {}
    if pyproject is not None:
        try:
            tool = tomllib.loads(pyproject.decode("utf-8")).get("tool", {})
        except (UnicodeDecodeError, tomllib.TOMLDecodeError):
            tool = {"unparsed": hashlib.sha256(pyproject).hexdigest()}
    parts: dict[str, object] = {
        "interpreter": platform.python_version(),
        "uv_lock": hashlib.sha256(lock or b"").hexdigest(),
        "pyproject_tool": tool,
    }
    if runtime_images is not None:
        parts["runtime_images"] = dict(runtime_images)
    return _digest(parts)


def _digest(value: object) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def plan_sha256(plan: Mapping[str, object]) -> str:
    """Канонический digest плана: порядок ключей не важен, а любой изменённый байт меняет digest.

    Это тот же digest, который approval связывает с переходом как ``verification_plan_sha256``.
    """
    return operational_guards.verification_plan_digest(plan)


STAGE_FIELDS = frozenset(
    {
        "stage_id",
        "kind",
        "argv",
        "timeout_seconds",
        "selection",
        "nodeids",
        "environment_fingerprint",
    }
)


def plan_problems(plan: object) -> list[str]:
    """Нарушения формы плана в brief; пусто, если план корректен."""
    if not isinstance(plan, dict):
        return ["verification_plan must be an object"]
    problems: list[str] = []
    roles = (*PLAN_ROLES, MUTATION_QA_ROLE)
    if plan.get("role") not in roles:
        problems.append(f"verification_plan.role must be one of: {', '.join(roles)}")
    stages = plan.get("stages")
    if not isinstance(stages, list) or not stages:
        return [*problems, "verification_plan.stages must be a non-empty list"]
    for index, stage in enumerate(stages):
        where = f"verification_plan.stages[{index}]"
        if not isinstance(stage, dict) or set(stage) != STAGE_FIELDS:
            problems.append(
                f"{where} must have exactly: {', '.join(sorted(STAGE_FIELDS))}"
            )
            continue
        if stage["kind"] not in VERIFICATION_STAGE_KINDS:
            problems.append(f"{where}.kind is not a registered stage kind")
        if stage["selection"] not in VERIFICATION_PLAN_SELECTIONS:
            problems.append(f"{where}.selection is not a registered selection")
        if not isinstance(stage["nodeids"], list) or not all(
            isinstance(item, str) for item in stage["nodeids"]
        ):
            problems.append(f"{where}.nodeids must be a list of strings")
    return problems


def _stage(
    template: Mapping[str, object],
    impact: ImpactSet,
    *,
    widen: bool,
    fingerprint: str,
) -> JsonObject:
    """Стадия плана по шаблону политики: выбор тестов применяется только к стадии pytest."""
    argv = list(cast(Sequence[str], template["argv"]))
    selection, nodeids = "full", []
    if template["kind"] == PYTEST_KIND and not widen:
        selection, nodeids = "focused", list(impact.related_tests)
        argv += nodeids
    return {
        "stage_id": template["stage_id"],
        "kind": template["kind"],
        "argv": argv,
        "timeout_seconds": template["timeout_seconds"],
        "selection": selection,
        "nodeids": nodeids,
        "environment_fingerprint": fingerprint,
    }


def ticket_diff_active(
    policy: Mapping[str, object], integration_ref: str | None
) -> bool:
    """Whether a plan selects the ticket's own diff: the frozen flag is on and the target is ``integration/*``."""
    return bool(policy.get("ticket_diff_selection")) and bool(
        integration_ref and integration_ref.startswith(TICKET_DIFF_REF_PREFIX)
    )


def _ticket_diff_stage(
    template: Mapping[str, object],
    selection: TicketDiffSelection | TicketImpactSelection,
    *,
    fingerprint: str,
    label: str = TICKET_DIFF,
) -> JsonObject:
    """A pytest stage of a scoped plan: exactly the selection's Python test modules, never widened."""
    argv = list(cast(Sequence[str], template["argv"]))
    nodeids = list(selection.python_tests)
    return {
        "stage_id": template["stage_id"],
        "kind": template["kind"],
        "argv": argv + nodeids,
        "timeout_seconds": template["timeout_seconds"],
        "selection": label,
        "nodeids": nodeids,
        "environment_fingerprint": fingerprint,
    }


def _cargo_stage(
    target: CargoTarget,
    *,
    timeout_seconds: object,
    fingerprint: str,
    label: str = TICKET_DIFF,
) -> JsonObject:
    """A ``custom`` stage that runs one cargo test target of the diff."""
    return {
        "stage_id": "cargo-test-" + target.target_id.replace("::", "-"),
        "kind": "custom",
        "argv": target.argv(),
        "timeout_seconds": timeout_seconds,
        "selection": label,
        "nodeids": [target.target_id],
        "environment_fingerprint": fingerprint,
    }


def _acceptance_stage(
    command: str, index: int, *, timeout_seconds: object, fingerprint: str
) -> JsonObject:
    """A ``custom`` stage that runs one project command an acceptance criterion names (#1715)."""
    return {
        "stage_id": f"acceptance-command-{index}",
        "kind": "custom",
        "argv": shlex.split(command),
        "timeout_seconds": timeout_seconds,
        "selection": "full",
        "nodeids": [],
        "environment_fingerprint": fingerprint,
    }


def without_own_stage(
    commands: Sequence[str], stages: Sequence[Mapping[str, object]]
) -> list[str]:
    """The commands that no whole-run stage of ``stages`` already runs."""
    running = {
        shlex.join(cast(Sequence[str], stage["argv"]))
        for stage in stages
        if stage["selection"] == "full"
    }
    return [command for command in commands if command not in running]


def scoped_section(plan: Mapping[str, object]) -> Mapping[str, object] | None:
    """The ``ticket_diff`` or ``ticket_impact`` section of a scoped plan; ``None`` for others."""
    section = plan.get("ticket_diff", plan.get("ticket_impact"))
    return cast(Mapping[str, object], section) if section is not None else None


def uncovered_tests(plan: Mapping[str, object]) -> list[str]:
    """Связанные тесты ImpactSet, которые план не выбирает (ADR 0023, раздел 6).

    Тесты покрыты, если любая стадия pytest имеет выбор ``full`` либо ``nodeids`` перечисляют сам
    тестовый файл целиком: nodeid внутри файла (``file::test``) файл не покрывает. План с разделом
    ``ticket_diff`` или ``ticket_impact`` проверяется по своему выбору (``_uncovered_diff_tests``).
    """
    if scoped_section(plan) is not None:
        return _uncovered_diff_tests(plan)
    impact = cast(Mapping[str, Sequence[str]], plan["impact"])
    related = list(impact["related_tests"])
    stages = [
        stage
        for stage in cast(Sequence[Mapping[str, object]], plan["stages"])
        if stage["kind"] == PYTEST_KIND
    ]
    if any(stage["selection"] == "full" for stage in stages):
        return []
    selected = {
        nodeid for stage in stages for nodeid in cast(Sequence[str], stage["nodeids"])
    }
    return [path for path in related if path not in selected]


def _uncovered_diff_tests(plan: Mapping[str, object]) -> list[str]:
    """Tests of a scoped plan's selection that no stage selects (ADR 0023, section 7).

    A Python test is covered by a ``full`` pytest stage or by a stage listing its module; a cargo
    target only by a stage listing its ``target_id``. The plan's ``impact`` does not count: the
    section is the selection. Python tests come first, in plan order.
    """
    diff = cast(Mapping[str, object], scoped_section(plan))
    python_tests = cast(Sequence[str], diff["python_tests"])
    cargo_targets = cast(Sequence[Mapping[str, str]], diff["cargo_targets"])
    stages = cast(Sequence[Mapping[str, object]], plan["stages"])
    selected = {
        nodeid for stage in stages for nodeid in cast(Sequence[str], stage["nodeids"])
    }
    full = any(
        stage["kind"] == PYTEST_KIND and stage["selection"] == "full"
        for stage in stages
    )
    python = [path for path in python_tests if not full and path not in selected]
    cargo = [
        target["target_id"]
        for target in cargo_targets
        if target["target_id"] not in selected
    ]
    return python + cargo


def require_covered(
    plan: Mapping[str, object], acceptance_commands: Sequence[str] = ()
) -> None:
    """Отказать ``impact_not_covered``, если план не выбирает связанный тест ImpactSet.

    Это машинная проверка dispatch propose и create для code-review и qa; текст отчёта роли её
    не заменяет.
    """
    planned = cast(Sequence[str], plan.get("acceptance_commands") or ())
    unplanned = [
        command
        for command in without_own_stage(
            acceptance_commands, cast(Sequence[Mapping[str, object]], plan["stages"])
        )
        if command not in planned
    ]
    if unplanned and scoped_section(plan) is not None:
        raise CoordinatorError(
            "the QA verification plan has no stage for the acceptance command(s): "
            + ", ".join(unplanned),
            fmea=FmeaId.ACCEPTANCE_CRITERION_WITHOUT_STAGE,
        )
    missing = uncovered_tests(plan)
    if missing and scoped_section(plan) is not None:
        raise CoordinatorError(
            f"{IMPACT_NOT_COVERED}: the verification plan skips "
            f"{len(missing)} test(s) of the ticket diff selection: {', '.join(missing)}",
            remedy="select every test of the ticket diff (a pytest stage listing each module "
            "and a cargo stage per target), then propose the dispatch again",
        )
    if missing:
        raise CoordinatorError(
            f"{IMPACT_NOT_COVERED}: the verification plan does not select "
            f"{len(missing)} related test(s): {', '.join(missing)}",
            remedy="widen the pytest stage selection to full or select every related test "
            "of the impact set, then propose the dispatch again",
        )


def build_plan(
    repo: Path,
    policy: Mapping[str, object],
    *,
    base: str,
    candidate: str,
    role: str,
    backend: ParserBackend | None = None,
    repo_map_policy: RepoMapPolicy | None = None,
    runtime_images: Mapping[str, str | None] | None = None,
    integration_ref: str | None = None,
    qa_scope: str | None = None,
    acceptance_commands: Sequence[str] = (),
) -> JsonObject:
    """План проверки роли для diff ``base..candidate`` по замороженной ``policy``.

    Стадия pytest получает ``full`` при неизвестном влиянии (конфиг сборки, ``conftest.py``,
    удалённый или переименованный модуль, порог ``max_related_tests``, недоступный парсер) и для
    QA, иначе ``focused`` по ``related_tests`` без отсечения. ``focused`` без тестов не выбирает
    ничего: исполнитель отчитывается ``not_run``, а не запускает весь набор.

    Если политика включает ``ticket_diff_selection`` и ``integration_ref`` — ``integration/*``,
    план выбирает ровно тесты diff самого тикета (ADR 0023, раздел 7): стадия pytest получает
    ``ticket-diff`` по добавленным и изменённым тестовым модулям, а каждая цель cargo test из diff
    добавляется стадией ``custom``. Выбор не расширяется до ``full`` ни ``unknown``, ни ролью QA.

    Для QA batch bugfix ``qa_scope`` задан, и флаг ``ticket_diff_selection`` не действует (#1539):
    план выбирает ``ticket-impact`` (раздел ``ticket_impact``) — тесты diff тикета и
    ``related_tests`` ChangeImpact. Любая причина ``unknown``, ``qa_scope == "full"`` или пустой
    выбор расширяют его до обычного плана QA, где все стадии ``full``.

    ``acceptance_commands`` — команды проекта, которые называют критерии приёмки тикета (#1715).
    План QA с выбором ``ticket-diff`` или ``ticket-impact`` запускает каждую отдельной последней
    стадией; обычный план QA их не получает: полный gate проекта уже содержит эти команды.
    """
    if role not in PLAN_ROLES:
        raise CoordinatorError(
            f"a verification plan is not built for role {role!r}",
            remedy=f"build a plan only for: {', '.join(PLAN_ROLES)}",
        )
    threshold = cast(int, policy["max_related_tests"])
    impact = compute_change_impact(
        repo,
        base,
        candidate,
        backend=backend,
        policy=repo_map_policy,
        max_related_tests=threshold,
    )
    fingerprint = environment_fingerprint(repo, candidate, runtime_images)
    if role == "qa" and qa_scope is not None:
        impact_selection = ticket_impact_selection(
            ticket_diff_selection(repo, base, candidate, policy=repo_map_policy),
            impact,
            full_requested=qa_scope == "full",
        )
        if not impact_selection.full:
            return _ticket_diff_plan(
                policy,
                impact,
                impact_selection,
                base=base,
                candidate=candidate,
                role=role,
                fingerprint=fingerprint,
                section="ticket_impact",
                label=TICKET_IMPACT,
                acceptance_commands=acceptance_commands,
            )
    elif ticket_diff_active(policy, integration_ref):
        return _ticket_diff_plan(
            policy,
            impact,
            ticket_diff_selection(repo, base, candidate, policy=repo_map_policy),
            base=base,
            candidate=candidate,
            role=role,
            fingerprint=fingerprint,
            acceptance_commands=acceptance_commands if role == "qa" else (),
        )
    widen = role == "qa" or bool(impact.unknown)
    return {
        "base_sha": base,
        "candidate_sha": candidate,
        "role": role,
        "max_related_tests": threshold,
        "impact": impact.to_json(),
        "stages": [
            _stage(template, impact, widen=widen, fingerprint=fingerprint)
            for template in cast(Sequence[Mapping[str, object]], policy["stages"])
        ],
    }


def build_mutation_plan(
    repo: Path,
    *,
    base: str,
    candidate: str,
    tool: str,
    timeout_seconds: int,
    backend: ParserBackend | None = None,
    repo_map_policy: RepoMapPolicy | None = None,
) -> JsonObject:
    """The plan of the ``mutation-qa`` phase for ``base..candidate``: one ``mutation`` stage over
    the changed files (ADR 0054, section 1).

    ``argv`` names the operation of the runner, never a shell command. ``nodeids`` are the related
    and the changed test modules inside the project's pytest ``testpaths``: a module of another
    runner ends the project's pytest in code 4 (issue #1330). An empty list means the whole suite,
    which the plan selects when no test is known or when the import graph may hide one.
    """
    impact = compute_change_impact(
        repo, base, candidate, backend=backend, policy=repo_map_policy
    )
    diff = ticket_diff_selection(repo, base, candidate, policy=repo_map_policy)
    hidden = any(reason.code in _TESTS_HIDDEN for reason in impact.unknown)
    pyproject = blob_contents(repo, candidate, ["pyproject.toml"], _GIT_TIMEOUT_SECONDS)
    roots = pytest_testpaths(pyproject["pyproject.toml"])
    related = [
        path
        for path in impact.related_tests
        if roots is None or under_testpaths(path, roots)
    ]
    tests = [] if hidden else sorted({*related, *diff.python_tests})
    return {
        "base_sha": base,
        "candidate_sha": candidate,
        "role": MUTATION_QA_ROLE,
        "impact": impact.to_json(),
        "stages": [
            {
                "stage_id": MUTATION_STAGE_ID,
                "kind": MUTATION_KIND,
                "argv": [MUTATION_QA_ROLE, tool],
                "timeout_seconds": timeout_seconds,
                "selection": CHANGED_FILES,
                "nodeids": tests,
                "environment_fingerprint": environment_fingerprint(repo, candidate),
            }
        ],
    }


def build_expected_plan(
    repo: Path,
    policy: Mapping[str, object],
    *,
    base: str,
    snapshot: str,
    expected_files: Sequence[str],
    repo_map_policy: RepoMapPolicy | None = None,
    runtime_images: Mapping[str, str | None] | None = None,
) -> JsonObject:
    """The ticket-diff plan of a first developer: committed ``base..snapshot`` tests only.

    A first developer has no diff of its own yet, so the plan selects tests strictly from
    ``base..snapshot`` and never guesses tests from ``expected_files`` (issue #1617); static
    policy stages still apply, and ``diff_source`` preserves ``expected_files`` for traceability.
    The caller builds it only when ``ticket_diff_active`` holds.
    """
    threshold = cast(int, policy["max_related_tests"])
    impact = compute_change_impact(
        repo, base, snapshot, policy=repo_map_policy, max_related_tests=threshold
    )
    selection = ticket_diff_selection(repo, base, snapshot, policy=repo_map_policy)
    plan = _ticket_diff_plan(
        policy,
        impact,
        selection,
        base=base,
        candidate=snapshot,
        role="developer",
        fingerprint=environment_fingerprint(repo, snapshot, runtime_images),
    )
    plan["diff_source"] = {
        "kind": EXPECTED_FILES_SOURCE,
        "expected_files": sorted(set(expected_files)),
    }
    return plan


def _ticket_diff_plan(
    policy: Mapping[str, object],
    impact: ImpactSet,
    selection: TicketDiffSelection | TicketImpactSelection,
    *,
    base: str,
    candidate: str,
    role: str,
    fingerprint: str,
    section: str = "ticket_diff",
    label: str = TICKET_DIFF,
    acceptance_commands: Sequence[str] = (),
) -> JsonObject:
    """The plan of a scoped selection: the template stages, one cargo stage per target, then one
    stage per acceptance command that no other stage runs, last because it is the longest and QA
    stops on a failure.

    ``section`` and ``label`` name the selection: ``ticket_diff``/``ticket-diff`` for the ticket's
    own diff, ``ticket_impact``/``ticket-impact`` for a bugfix QA. A pytest stage that selects no
    test gets no command; ``not_run_stages`` names it with the reason ``no-tests-in-diff``, so the
    brief says why the tests do not run."""
    templates = cast(Sequence[Mapping[str, object]], policy["stages"])
    stages: list[JsonObject] = [
        _ticket_diff_stage(template, selection, fingerprint=fingerprint, label=label)
        if template["kind"] == PYTEST_KIND
        else _stage(template, impact, widen=True, fingerprint=fingerprint)
        for template in templates
    ]
    pytest_timeout = next(
        template["timeout_seconds"]
        for template in templates
        if template["kind"] == PYTEST_KIND
    )
    stages += [
        _cargo_stage(
            target, timeout_seconds=pytest_timeout, fingerprint=fingerprint, label=label
        )
        for target in selection.cargo_targets
    ]
    acceptance_commands = without_own_stage(acceptance_commands, stages)
    stages += [
        _acceptance_stage(
            command,
            index,
            timeout_seconds=max(cast(int, item["timeout_seconds"]) for item in templates),
            fingerprint=fingerprint,
        )
        for index, command in enumerate(acceptance_commands, start=1)
    ]
    plan: JsonObject = {
        "base_sha": base,
        "candidate_sha": candidate,
        "role": role,
        "max_related_tests": policy["max_related_tests"],
        "impact": impact.to_json(),
        section: {
            "python_tests": list(selection.python_tests),
            "cargo_targets": [
                {"target_id": target.target_id, "argv": target.argv()}
                for target in selection.cargo_targets
            ],
        },
        "stages": stages,
    }
    if acceptance_commands:
        plan["acceptance_commands"] = list(acceptance_commands)
    not_run = [
        {"stage_id": stage["stage_id"], "reason": NO_TESTS_IN_DIFF}
        for stage in stages
        if stage["kind"] == PYTEST_KIND and not stage["nodeids"]
    ]
    if not_run:
        plan["not_run_stages"] = not_run
    return plan
