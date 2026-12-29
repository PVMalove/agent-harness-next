#!/usr/bin/env python3
# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""Выполнение проверок качества через выбранный политикой checkout с безопасными свидетельствами."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from ..errors import INTERNAL_INVARIANT_REMEDY, HarnessError
from ..fmea.ids import FmeaId
from ..storage import storage_path
from .junit import failed_nodeids
from .stage_evidence import (
    FileRef,
    StageEvidence,
    StageEvidenceDocument,
    StageEvidenceError,
)

SENSITIVE_OUTPUT: tuple[
    tuple[re.Pattern[str], str],
    tuple[re.Pattern[str], str],
    tuple[re.Pattern[str], str],
] = (
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b"), "<REDACTED_GITHUB_TOKEN>"),
    (
        re.compile(
            r"(?i)(\b(?:api[_-]?key|credential|token|password|secret)\s*(?:[:=]|is)\s*)\S+"
        ),
        r"\1<redacted>",
    ),
    (re.compile(r"(?i)(\bauthorization\s*:\s*(?:bearer\s+)?)\S+"), r"\1<redacted>"),
)


# Bound for one Git plumbing command of the clean checkout: `checkout` writes a full tree.
GIT_TIMEOUT_SECONDS = 300
# Default upper bound for a single QA command executed directly on the host.
DEFAULT_COMMAND_TIMEOUT_SECONDS = 1800
_PYTHON_LAUNCHERS = frozenset({"python", "python3", "py"})
# The first word of a shell command when it is a bare token: no quote, escape or whitespace.
_BARE_FIRST_WORD = re.compile(r"\s*([^\s'\"\\]+)(?=\s|$)")


class GateRunnerError(HarnessError):
    """Политика не смогла безопасно подготовить запрошенный checkout."""

    partial_result: GateResult | None = None


class ExecutionPolicy(Protocol):
    """Выбор checkout и границы изоляции для одного выполнения проверок качества."""

    @property
    def is_cold(self) -> bool:
        """Whether commands run in a fresh clean-room checkout without warm local caches."""
        ...

    def checkout(self) -> AbstractContextManager[Path]:
        """Предоставить контекстный менеджер с рабочим каталогом checkout."""
        ...

    def default_evidence_context(self) -> EvidenceContext | None:
        """Return default evidence identity when the caller passed none."""
        ...

    def executor(self) -> GroupExecutor:
        """Return the executor that runs command groups under this policy."""
        ...


def _run_git(command: list[str]) -> subprocess.CompletedProcess[str]:
    """Run one bounded Git command of the checkout preparation; an unlaunchable or hung Git is a gate error."""
    try:
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=GIT_TIMEOUT_SECONDS,
            env={**os.environ, "LC_ALL": "C"},
        )
    except subprocess.TimeoutExpired as exc:
        raise GateRunnerError(
            f"Git did not finish within {GIT_TIMEOUT_SECONDS} seconds while preparing the clean QA checkout",
            fmea=FmeaId.QA_CHECKOUT_GIT_TIMEOUT,
        ) from exc
    except OSError as exc:
        raise GateRunnerError(
            f"could not run Git to prepare the clean QA checkout: {sanitise(str(exc))}",
            fmea=FmeaId.GIT_NOT_FOUND,
        ) from exc


@dataclass(frozen=True)
class LocalPolicy:
    """Запуск проверок качества в существующем checkout вызывающей стороны."""

    root: Path
    command_timeout_seconds: float | None = DEFAULT_COMMAND_TIMEOUT_SECONDS

    @property
    def is_cold(self) -> bool:
        return False

    @contextmanager
    def checkout(self) -> Iterator[Path]:
        """Предоставить контекстный менеджер для локального checkout."""
        yield self.root.resolve()

    def default_evidence_context(self) -> EvidenceContext | None:
        return None

    def executor(self) -> GroupExecutor:
        return HostExecutor(command_timeout_seconds=self.command_timeout_seconds)


@dataclass(frozen=True)
class CleanRoomPolicy:
    """Запуск проверок качества в изолированном checkout, привязанном к коммиту-кандидату."""

    repository: Path
    candidate_commit: str
    command_timeout_seconds: float | None = DEFAULT_COMMAND_TIMEOUT_SECONDS

    @property
    def is_cold(self) -> bool:
        return True

    def default_evidence_context(self) -> EvidenceContext | None:
        return EvidenceContext(self.candidate_commit)

    def executor(self) -> GroupExecutor:
        return HostExecutor(
            self.repository,
            command_timeout_seconds=self.command_timeout_seconds,
        )

    @contextmanager
    def checkout(self) -> Iterator[Path]:
        """Создать временный отдельный репозиторий на коммите-кандидате и удалить его при выходе."""
        if (
            not isinstance(self.candidate_commit, str)
            or re.fullmatch(r"[0-9a-fA-F]{7,64}", self.candidate_commit.strip()) is None
        ):
            raise GateRunnerError(
                "candidate_commit must be a hexadecimal commit SHA",
                remedy="pass candidate_commit as a 7-64 character hex commit SHA",
            )

        temporary_parent = storage_path(self.repository, "runs", "qa")
        try:
            temporary_parent.mkdir(parents=True, exist_ok=True)
            checkout_root = Path(
                tempfile.mkdtemp(prefix="agent-harness-qa-", dir=temporary_parent)
            )
        except OSError as exc:
            raise GateRunnerError(
                f"could not prepare clean QA checkout storage {temporary_parent}: {sanitise(str(exc))}",
                fmea=FmeaId.QA_ENVIRONMENT_REFUSAL,
            ) from exc
        checkout = checkout_root / "checkout"
        try:
            self._populate(checkout)
            resolved: subprocess.CompletedProcess[str] = _run_git(
                ["git", "-C", str(checkout), "rev-parse", "--verify", "HEAD^{commit}"]
            )
            if (
                resolved.returncode != 0
                or resolved.stdout.strip() != self.candidate_commit
            ):
                raise GateRunnerError(
                    "clean QA checkout HEAD does not match the pinned candidate commit",
                    remedy=f"verify commit {self.candidate_commit} exists and resolves cleanly, then retry",
                )
            status: subprocess.CompletedProcess[str] = _run_git(
                [
                    "git",
                    "-C",
                    str(checkout),
                    "status",
                    "--porcelain",
                    "--untracked-files=all",
                ]
            )
            if status.returncode != 0 or status.stdout:
                raise GateRunnerError(
                    "clean QA checkout contains mutable files",
                    remedy=(
                        "inspect the 'git status' error above and fix the repository before retrying"
                        if status.returncode != 0
                        else "the freshly created clean QA checkout should start clean -- "
                        + INTERNAL_INVARIANT_REMEDY
                    ),
                )
            yield checkout
        finally:
            # The checkout is a standalone repository: removing the directory leaves nothing
            # registered in the main repository's .git.
            shutil.rmtree(checkout_root, onexc=_remove_read_only)

    def _populate(self, checkout: Path) -> None:
        """Build a standalone repository at the candidate without writing to the main repository's .git.

        The checkout borrows objects through alternates and copies the local and remote-tracking
        refs, so `git status` and `merge-base HEAD origin/<branch>` behave as in a linked worktree.
        """
        repository = str(self.repository)
        found = _run_git(
            [
                "git",
                "-C",
                repository,
                "cat-file",
                "-e",
                f"{self.candidate_commit}^{{commit}}",
            ]
        )
        if found.returncode != 0 and not _is_environment_refusal(_git_detail(found)):
            raise GateRunnerError(
                f"candidate commit {self.candidate_commit} is not a commit in {self.repository}",
                fmea=FmeaId.QA_CANDIDATE_COMMIT_MISSING,
            )
        self._require(found, "cat-file", self.repository)
        common_dir = _run_git(
            [
                "git",
                "-C",
                repository,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ]
        )
        self._require(common_dir, "rev-parse", self.repository)
        common = Path(common_dir.stdout.strip())
        self._require(
            _run_git(["git", "init", "--quiet", "--template=", str(checkout)]),
            "init",
            checkout,
        )
        alternates = checkout / ".git" / "objects" / "info" / "alternates"
        try:
            alternates.parent.mkdir(parents=True, exist_ok=True)
            alternates.write_bytes(f"{common / 'objects'}\n".encode("utf-8"))
            # A shallow source ends its history at a boundary; the checkout must share it,
            # as a linked worktree would, or history walks stop at missing parents.
            if (common / "shallow").is_file():
                shutil.copyfile(common / "shallow", checkout / ".git" / "shallow")
        except OSError as exc:
            raise _checkout_failure(
                "alternates",
                sanitise(str(exc)),
                alternates.parent,
                self.candidate_commit,
                refused=True,
            ) from exc
        self._require(
            _run_git(
                [
                    "git",
                    "-C",
                    str(checkout),
                    "fetch",
                    "--quiet",
                    "--no-tags",
                    "--update-head-ok",
                    str(common),
                    "+refs/heads/*:refs/heads/*",
                    "+refs/remotes/*:refs/remotes/*",
                ]
            ),
            "fetch",
            checkout,
        )
        self._require(
            _run_git(
                [
                    "git",
                    "-C",
                    str(checkout),
                    "-c",
                    "advice.detachedHead=false",
                    "checkout",
                    "--quiet",
                    "--detach",
                    self.candidate_commit,
                ]
            ),
            "checkout",
            checkout,
        )

    def _require(
        self, completed: subprocess.CompletedProcess[str], step: str, path: Path
    ) -> None:
        """Raise a classified gate error when one Git step of the clean checkout failed."""
        if completed.returncode != 0:
            raise _checkout_failure(
                step, _git_detail(completed), path, self.candidate_commit
            )


def _remove_read_only(
    function: Callable[[str], object], path: str, _error: BaseException
) -> None:
    """Remove read-only entries during checkout cleanup.

    Windows refuses to delete a read-only file; POSIX refuses to delete any entry of a
    read-only directory, so the parent directory gets owner access too before the retry.
    """
    parent = os.path.dirname(path)
    if parent:
        os.chmod(parent, os.stat(parent).st_mode | stat.S_IRWXU)
    mode = stat.S_IRWXU if os.path.isdir(path) else (stat.S_IREAD | stat.S_IWRITE)
    os.chmod(path, mode)
    if function is os.open:  # type: ignore[comparison-overlap]
        shutil.rmtree(path, onexc=_remove_read_only)
    else:
        function(path)


# Git and OS wording of a write the environment refused (permissions, read-only mount, sandbox).
_ENVIRONMENT_REFUSALS = (
    "permission denied",
    "read-only file system",
    "operation not permitted",
)


def _git_detail(completed: subprocess.CompletedProcess[str]) -> str:
    """The sanitised diagnostic of a finished Git command."""
    return sanitise((completed.stderr or completed.stdout).strip())


def _is_environment_refusal(detail: str) -> bool:
    """Whether a failure text names a write the environment refused."""
    lowered = detail.lower()
    return any(marker in lowered for marker in _ENVIRONMENT_REFUSALS)


def _checkout_failure(
    step: str, detail: str, path: Path, candidate: str, *, refused: bool = False
) -> GateRunnerError:
    """Classify a failed clean-checkout step as an environment refusal or a repository problem."""
    message = (
        f"could not create clean QA checkout ({step}): {detail or 'unknown error'}"
    )
    if refused or _is_environment_refusal(detail):
        return GateRunnerError(
            f"{message}; refused path: {path}", fmea=FmeaId.QA_ENVIRONMENT_REFUSAL
        )
    return GateRunnerError(
        message,
        remedy=f"repository or candidate problem: inspect the git error above and fix the "
        f"repository or candidate commit {candidate} before retrying",
    )


@dataclass(frozen=True)
class GateResult:
    """Общие свидетельства QA для локальной и чистой (clean-room) политик."""

    checks: list[dict[str, str]]
    artifact: str
    duration_seconds: float
    evidence: EvidenceBundle | None = None

    @property
    def passed(self) -> bool:
        """Проверить, завершились ли все проверки успешно."""
        return all(check["result"] == "pass" for check in self.checks)


@dataclass(frozen=True)
class StageCommand:
    """One executed QA stage command: the approved text, what ran, its exit code and sanitised output."""

    command: str
    executed: str
    exit_code: int
    output: str
    stdout: str = ""
    stderr: str = ""
    duration_ms: int = 0
    failed_nodeids: tuple[str, ...] = ()
    # The command ran but selected nothing (pytest exit 5): never a pass, never a failure.
    not_run: bool = False
    # The failure domain the runtime classified the ending of a containerised command as
    # (ADR 0022, section 3); ``None`` when the exit code is the command's own result.
    domain: str | None = None


# The environment a gate command sees (ADR 0023, sections 4 and 5): where it may write the JUnit
# report whose failed nodeids become stage evidence, and the mark of a run that must stay cold.
STAGE_ENV_JUNIT = "HARNESS_STAGE_JUNIT_XML"
STAGE_ENV_COLD = "HARNESS_VERIFY_COLD"
QA_ARTIFACTS_DIRECTORY = "qa-artifacts"
EVIDENCE_TRAILER = "stage-evidence:"
_TRAILER_LINE = re.compile(r"^stage-evidence: (\S+) sha256:([0-9a-f]{64})$")


@dataclass(frozen=True)
class PlannedStage:
    """What a verification plan says about one stage: its kind, selection and explicit node ids."""

    stage_id: str
    kind: str
    selection: str
    nodeids: tuple[str, ...] | None = None


@dataclass(frozen=True)
class EvidenceContext:
    """What identifies a verification run in its stage evidence.

    ``planned`` describes the executed commands by stage id (``gate-1`` ...); ``unselected`` lists
    plan stages that selected no test, which the evidence records as ``not_run`` without a command.
    """

    candidate_sha: str
    plan_sha256: str | None = None
    image_digest: str | None = None
    environment_fingerprint: str | None = None
    planned: tuple[PlannedStage, ...] = ()
    unselected: tuple[PlannedStage, ...] = ()


@dataclass(frozen=True)
class EvidenceBundle:
    """The stage-evidence document of one run and the sanitised output streams it references."""

    document: StageEvidenceDocument
    files: dict[str, str]


_LOG_COMMAND = re.compile(r"^\$ (.*)$")
# A command with a line break takes one line too: a JSON string after this marker. A one-line
# command stays verbatim after `$ `, so a log of the earlier format reads the same.
_LOG_ENCODED_COMMAND = re.compile(r"^\$json (.*)$")
_LOG_EXIT = re.compile(r"^exit_code=(-?\d+)$")


def _command_line(command: str) -> str:
    """Строка команды в блоке: дословно либо JSON-строкой, если в команде есть перевод строки."""
    if command.splitlines() in ([], [command]):
        return f"$ {command}"
    return f"$json {json.dumps(command)}"


def _logged_command(line: str) -> str | None:
    """Команда из строки блока в исходном виде или ``None``, если строка не начинает блок."""
    verbatim = _LOG_COMMAND.match(line)
    if verbatim is not None:
        return verbatim.group(1)
    encoded = _LOG_ENCODED_COMMAND.match(line)
    if encoded is None:
        return None
    try:
        command = json.loads(encoded.group(1))
    except ValueError:
        return None
    return command if isinstance(command, str) else None


def format_command_log(command: str, returncode: int, output: str) -> str:
    """Сформировать блок команды в артефакте QA: $ <команда>, exit_code=<код> и вывод."""
    return f"{_command_line(command)}\nexit_code={returncode}\n{output}\n"


def parse_command_log(lines: list[str]) -> list[tuple[str, int]]:
    """Извлечь пары (команда, код возврата) для каждого блока из лога в порядке записи."""
    commands: list[tuple[str, int]] = []
    for index, line in enumerate(lines[:-1]):
        command = _logged_command(line)
        exit_code = _LOG_EXIT.match(lines[index + 1]) if command is not None else None
        if command is not None and exit_code is not None:
            commands.append((command, int(exit_code.group(1))))
    return commands


def format_evidence_trailer(path: str, sha256: str) -> str:
    """The last line of a QA log: where the stage-evidence document lies and its sha256."""
    return f"{EVIDENCE_TRAILER} {path} sha256:{sha256}\n"


def parse_evidence_trailer(lines: list[str]) -> tuple[str, str] | None:
    """The ``(path, sha256)`` the QA log's trailer line links to, or ``None`` without one."""
    for line in reversed(lines):
        found = _TRAILER_LINE.match(line)
        if found is not None:
            return found.group(1), found.group(2)
    return None


def _stream_ref(files: dict[str, str], directory: str, kind: str, text: str) -> FileRef:
    """Register one output stream under its content address and reference it."""
    return _stored_ref(files, directory, f"{kind}.txt", text)


def _stored_ref(files: dict[str, str], directory: str, suffix: str, text: str) -> FileRef:
    """Register one text file under its content address and reference it."""
    sha256 = hashlib.sha256(text.encode("utf-8")).hexdigest()
    name = f"{sha256}.{suffix}"
    relative = f"{directory}/{name}" if directory else name
    files[relative] = text
    return FileRef(relative, sha256)


def _unselected_stage(context: EvidenceContext, stage: PlannedStage) -> StageEvidence:
    """A plan stage that selected no test: ``not_run``, with no command, streams or exit code."""
    return StageEvidence(
        stage_id=stage.stage_id,
        kind=stage.kind,
        selection=stage.selection,
        candidate_sha=context.candidate_sha,
        plan_sha256=context.plan_sha256,
        image_digest=context.image_digest,
        environment_fingerprint=context.environment_fingerprint,
        result="not_run",
        exit_code=None,
        stdout=None,
        stderr=None,
        duration_ms=0,
        failed_nodeids=(),
        nodeids=stage.nodeids or (),
    )


def build_stage_evidence(
    context: EvidenceContext,
    entries: Sequence[tuple[str, StageCommand | None]],
    *,
    directory: str = QA_ARTIFACTS_DIRECTORY,
    kinds: Mapping[str, str] | None = None,
    selections: Mapping[str, str] | None = None,
    mutation_reports: Mapping[str, str] | None = None,
) -> EvidenceBundle:
    """The ``stage-evidence.v1`` document of a run, in execution order.

    ``entries`` pair a stage id with the command that ran, or with ``None`` for a command the run
    never reached, which is ``not_run`` whatever the reason. Output streams are stored apart, each
    under its own sha256. ``kinds`` and ``selections`` name a stage's kind and test selection by
    stage id; a stage they do not name is a ``custom`` command with the ``full`` selection.
    ``mutation_reports`` holds the ``mutation-report.v1`` text of a mutation stage by stage id; the
    report is stored under its own sha256 beside the streams (ADR 0054).
    """
    files: dict[str, str] = {}
    stages: list[StageEvidence] = []
    planned = {stage.stage_id: stage for stage in context.planned}
    for stage_id, item in entries:
        failed = item is not None and item.exit_code != 0 and not item.not_run
        plan = planned.get(stage_id)
        stages.append(
            StageEvidence(
                stage_id=stage_id,
                kind=plan.kind if plan else (kinds or {}).get(stage_id, "custom"),
                selection=plan.selection
                if plan
                else (selections or {}).get(stage_id, "full"),
                candidate_sha=context.candidate_sha,
                plan_sha256=context.plan_sha256,
                image_digest=context.image_digest,
                environment_fingerprint=context.environment_fingerprint,
                result="not_run"
                if item is None or item.not_run
                else "fail"
                if failed
                else "pass",
                exit_code=None if item is None else item.exit_code,
                stdout=None
                if item is None
                else _stream_ref(files, directory, "stdout", item.stdout),
                stderr=None
                if item is None
                else _stream_ref(files, directory, "stderr", item.stderr),
                duration_ms=0 if item is None else item.duration_ms,
                failed_nodeids=item.failed_nodeids
                if item is not None and failed
                else (),
                nodeids=plan.nodeids if plan else None,
                mutation_report=_stored_ref(
                    files, directory, "mutation-report.json", mutation_reports[stage_id]
                )
                if mutation_reports and stage_id in mutation_reports
                else None,
            )
        )
    stages.extend(_unselected_stage(context, stage) for stage in context.unselected)
    # Round-trip through the validator: a writer can never emit a document its readers refuse.
    document = StageEvidenceDocument.from_json(
        StageEvidenceDocument(tuple(stages)).to_json()
    )
    return EvidenceBundle(document, files)


def project_python(checkout: Path) -> Path:
    """Выбрать детерминированный интерпретатор Python без обращения к PATH.

    Использует `.harness/.venv` в checkout (созданный через `make bootstrap`), иначе текущий интерпретатор.
    """
    venv_python = (
        checkout / ".harness" / ".venv" / "Scripts" / "python.exe"
        if sys.platform == "win32"
        else checkout / ".harness" / ".venv" / "bin" / "python"
    )
    if venv_python.is_file():
        return venv_python
    interpreter = Path(sys.executable)
    if interpreter.is_file():
        return interpreter
    raise GateRunnerError(
        "clean-room QA has no usable explicit Python interpreter",
        remedy="create the project's .harness/.venv before QA or run the coordinator with a valid Python interpreter",
    )


_clean_room_python = project_python


def _prepared_command(
    command: str | list[str], checkout: Path
) -> tuple[str | list[str], bool]:
    """Заменить системный вызов Python детерминированным перед выполнением команды.

    В строковой команде с голым первым словом-лаунчером заменяется только это слово, а остаток
    по-прежнему выполняет shell: операторы (`&&`, `|`, `;`), перенаправления и подстановки сохраняются.
    """
    original = command
    if isinstance(command, str):
        bare = _BARE_FIRST_WORD.match(command)
        if bare is not None and Path(bare.group(1)).name.lower() in _PYTHON_LAUNCHERS:
            interpreter = str(_clean_room_python(checkout))
            quoted = (
                subprocess.list2cmdline([interpreter])
                if sys.platform == "win32"
                else shlex.quote(interpreter)
            )
            return quoted + command[bare.end() :], True
        try:
            tokens = shlex.split(command)
        except ValueError:
            return command, True
        if not tokens:
            return command, True
        command = tokens
    if not command:
        return command, isinstance(command, str)
    launcher = Path(command[0]).name.lower()
    if launcher not in _PYTHON_LAUNCHERS:
        return original, isinstance(original, str)
    return [str(_clean_room_python(checkout)), *command[1:]], False


def sanitise(text: str) -> str:
    """Скрыть значения, похожие на секреты или токены, перед сохранением в артефакт."""
    for pattern, replacement in SENSITIVE_OUTPUT:
        text = pattern.sub(replacement, text)
    return text


_CARGO_FAILED_RE: re.Pattern[str] = re.compile(r"^test\s+(\S+)\s+\.\.\.\s+FAILED$")
_PYTEST_FAILED_RE: re.Pattern[str] = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)")
_DIAGNOSTIC_FAILURE_RE: re.Pattern[str] = re.compile(
    r"(?:panicked at|assertion\b.*failed|AssertionError|error\[E\d+\]:|^error:|^E\s{2,}|test result:\s*FAILED)"
)
_FAILED_EVIDENCE_LIMIT = 600


def concise_evidence(text: str, *, failed: bool = False) -> str:
    """Сформировать краткую строку свидетельств из вывода команды."""
    lines: list[str] = [
        line.strip() for line in sanitise(text).splitlines() if line.strip()
    ]
    if not lines:
        return "no output"
    if not failed:
        return lines[0][:240]

    failed_tests: list[str] = []
    diagnostics: list[str] = []
    seen_tests: set[str] = set()
    seen_diag: set[str] = set()
    for line in lines:
        cargo_match = _CARGO_FAILED_RE.match(line)
        if cargo_match:
            name = cargo_match.group(1)
            if name not in seen_tests:
                seen_tests.add(name)
                failed_tests.append(name)
            continue
        pytest_match = _PYTEST_FAILED_RE.match(line)
        if pytest_match:
            nodeid = pytest_match.group(1)
            if nodeid not in seen_tests:
                seen_tests.add(nodeid)
                failed_tests.append(nodeid)
            continue
        if _DIAGNOSTIC_FAILURE_RE.search(line) and line not in seen_diag:
            seen_diag.add(line)
            diagnostics.append(line)

    parts: list[str] = []
    if failed_tests:
        shown = ", ".join(failed_tests[:6])
        if len(failed_tests) > 6:
            shown = f"{shown} (+{len(failed_tests) - 6} more)"
        parts.append(f"failed: {shown}")
    if diagnostics:
        parts.append(" | ".join(diagnostics[:3]))
    if not parts:
        parts.append(" | ".join(lines[-4:]))
    summary = "; ".join(parts)
    if len(summary) <= _FAILED_EVIDENCE_LIMIT:
        return summary
    return summary[: _FAILED_EVIDENCE_LIMIT - 3] + "..."


@contextmanager
def _command_environment(storage_owner: Path) -> Iterator[dict[str, str]]:
    """The environment of the QA commands: temporary data in a fresh directory of the harness
    storage (`.harness/.sandboxes/runs/qa/tmp-*`), removed afterwards.

    The host /tmp may be read-only under an outer sandbox, and such a failure is no defect of the
    candidate. Git does not search above the directory for a repository, so a tool that runs Git
    there never finds the checkout's own.
    """
    try:
        parent = storage_path(storage_owner, "runs", "qa")
        parent.mkdir(parents=True, exist_ok=True)
        directory = Path(tempfile.mkdtemp(prefix="tmp-", dir=parent))
    except (OSError, ValueError) as exc:
        raise GateRunnerError(
            "could not prepare the QA temporary directory under .harness/.sandboxes/runs/qa "
            f"of {storage_owner}: {sanitise(str(exc))}",
            fmea=FmeaId.QA_ENVIRONMENT_REFUSAL,
        ) from exc
    try:
        ceilings = (os.environ.get("GIT_CEILING_DIRECTORIES", ""), str(directory))
        yield dict(
            os.environ,
            TMPDIR=str(directory),
            TMP=str(directory),
            TEMP=str(directory),
            GIT_CEILING_DIRECTORIES=os.pathsep.join(part for part in ceilings if part),
        )
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def _stage_environment(
    env: Mapping[str, str] | None, group: str, index: int, *, cold: bool
) -> dict[str, str]:
    """The environment of one command: cold for a clean-room run, and with its own JUnit report
    path when it has a temporary directory (ADR 0023, sections 4 and 5)."""
    command_env = dict(os.environ if env is None else env)
    if cold:
        command_env[STAGE_ENV_COLD] = "1"
    temporary = command_env.get("TMPDIR")
    if temporary:
        command_env[STAGE_ENV_JUNIT] = str(
            Path(temporary) / f"stage-{group}-{index}.junit.xml"
        )
    return command_env


def junit_failures(report: str | None, checkout: Path) -> tuple[str, ...]:
    """Exact failed nodeids from the JUnit report a command wrote at ``report``; none for a missing
    or broken one."""
    if not report:
        return ()
    try:
        text = Path(report).read_text(encoding="utf-8")
        return failed_nodeids(text, checkout).nodeids
    except (OSError, UnicodeDecodeError, StageEvidenceError):
        return ()


def _coerce_timeout_stream(stream: str | bytes | None) -> str:
    """Decode partial output captured on subprocess.TimeoutExpired."""
    if stream is None:
        return ""
    if isinstance(stream, bytes):
        return stream.decode("utf-8", errors="replace")
    return stream


def _execute_commands(
    commands: Sequence[str | list[str]],
    checkout: Path,
    *,
    stop_on_failure: bool,
    checks: list[dict[str, str]],
    outputs: list[str],
    started: float,
    stage: list[StageCommand] | None = None,
    env: Mapping[str, str] | None = None,
    group: str = "gate",
    unreached: list[str] | None = None,
    cold: bool = False,
    timeout_seconds: float | None = DEFAULT_COMMAND_TIMEOUT_SECONDS,
) -> None:
    """Run commands in one checkout, appending each check, artifact block and optional stage record.

    ``checks`` and ``outputs`` are the caller's accumulators, so an unlaunchable or timed-out
    command can still hand the evidence gathered so far back through
    ``GateRunnerError.partial_result``. A command that a failure stopped the run before is
    appended to ``unreached`` as its approved text.
    """
    for index, command in enumerate(commands):
        prepared, shell = _prepared_command(command, checkout)
        # The artifact shows what actually ran; the check keeps the approved command verbatim,
        # which is what a completion report is matched against.
        command_text = (
            prepared if isinstance(prepared, str) else subprocess.list2cmdline(prepared)
        )
        approved_text = approved_command_text(command)
        command_env = _stage_environment(env, group, index, cold=cold)
        began = time.monotonic()
        try:
            result: subprocess.CompletedProcess[str] = subprocess.run(
                prepared,
                cwd=checkout,
                env=command_env,
                shell=shell,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            stdout_part = _coerce_timeout_stream(exc.stdout)
            stderr_part = _coerce_timeout_stream(exc.stderr)
            combined_timeout = sanitise(
                stdout_part
                + ("\n" if stdout_part and stderr_part else "")
                + stderr_part
            )
            outputs.append(
                format_command_log(sanitise(command_text), -1, combined_timeout)
            )
            checks.append(
                {
                    "command": approved_text,
                    "result": "fail",
                    "evidence": (
                        f"timed out after {timeout_seconds}s; "
                        f"{concise_evidence(combined_timeout, failed=True)}"
                    ),
                }
            )
            failure = GateRunnerError(
                f"QA command timed out after {timeout_seconds} seconds: {sanitise(approved_text)}",
                remedy="investigate the hanging command or raise the QA command timeout before retrying",
            )
            failure.partial_result = GateResult(
                checks, "\n".join(outputs), time.monotonic() - started
            )
            raise failure from exc
        except OSError as exc:
            failure = GateRunnerError(
                f"could not launch QA command: {sanitise(str(exc))}",
                remedy="restore the command execution environment before an explicit retry",
            )
            failure.partial_result = GateResult(
                checks, "\n".join(outputs), time.monotonic() - started
            )
            raise failure from exc
        duration_ms = round((time.monotonic() - began) * 1000)
        combined: str = sanitise(
            (result.stdout or "")
            + ("\n" if result.stdout and result.stderr else "")
            + (result.stderr or "")
        )
        outputs.append(
            format_command_log(sanitise(command_text), result.returncode, combined)
        )
        checks.append(
            {
                "command": approved_text,
                "result": "pass" if result.returncode == 0 else "fail",
                "evidence": (
                    f"exit {result.returncode}; "
                    f"{concise_evidence(combined, failed=result.returncode != 0)}"
                ),
            }
        )
        if stage is not None:
            stage.append(
                StageCommand(
                    command=approved_text,
                    executed=sanitise(command_text),
                    exit_code=result.returncode,
                    output=combined,
                    stdout=sanitise(result.stdout or ""),
                    stderr=sanitise(result.stderr or ""),
                    duration_ms=duration_ms,
                    failed_nodeids=junit_failures(
                        command_env.get(STAGE_ENV_JUNIT), checkout
                    )
                    if result.returncode != 0
                    else (),
                )
            )
        if result.returncode != 0 and stop_on_failure:
            if unreached is not None:
                unreached.extend(
                    approved_command_text(item) for item in commands[index + 1 :]
                )
            break


def approved_command_text(command: str | list[str]) -> str:
    """The approved command as text: a string verbatim, an argument list as one command line."""
    return command if isinstance(command, str) else subprocess.list2cmdline(command)


def stage_ids(group: str, count: int) -> list[str]:
    """Stage ids of a group's commands: ``gate-1``, ``gate-2`` ..."""
    return [f"{group}-{number}" for number in range(1, count + 1)]


def _gate_entries(
    group: str, ran: Sequence[StageCommand], unreached: Sequence[str]
) -> list[tuple[str, StageCommand | None]]:
    """Evidence entries of one command group: the commands that ran, then those never reached."""
    ids = stage_ids(group, len(ran) + len(unreached))
    return [*zip(ids, ran, strict=False), *((i, None) for i in ids[len(ran) :])]


def _context(
    policy: ExecutionPolicy, evidence: EvidenceContext | None
) -> EvidenceContext | None:
    """The identity of the run's evidence: the caller's, else the policy's default, else none."""
    if evidence is not None:
        return evidence
    return policy.default_evidence_context()


RUN_ALWAYS = "always"
RUN_AFTER_FAILURE = "after-failure"
RUN_AFTER_SUCCESS = "after-success"


@dataclass(frozen=True)
class CommandGroup:
    """One group of a run: its commands, when it runs, and whether a failure stops the rest of it.

    ``always`` runs whatever came before; ``after-failure`` runs only when a command of an earlier
    group did not pass (the diagnostics of a failed preparation); ``after-success`` only when every
    earlier command passed.
    """

    group: str
    commands: Sequence[str | list[str]]
    run_when: str
    stop_on_failure: bool


@dataclass(frozen=True)
class GroupRun:
    """What one group did: the commands that ran, the approved texts never reached, its checks,
    and whether ``run_when`` kept the whole group from running."""

    group: CommandGroup
    ran: list[StageCommand]
    unreached: list[str]
    checks: list[dict[str, str]]
    skipped: bool


@dataclass(frozen=True)
class GroupContext:
    """What every group of a run shares: the artifact blocks, the start time and cold mode."""

    outputs: list[str]
    started: float
    cold: bool


@runtime_checkable
class GroupExecutor(Protocol):
    """The executor of the command groups of an execution policy (ADR 0022, section 3)."""

    def run_groups(
        self, groups: Sequence[CommandGroup], checkout: Path, run: GroupContext
    ) -> list[GroupRun]:
        """Run the groups in order in ``checkout`` and answer one ``GroupRun`` per group."""
        ...


def _runs(group: CommandGroup, failed: bool) -> bool:
    """Whether a group runs after earlier groups that did or did not fail."""
    if group.run_when == RUN_AFTER_FAILURE:
        return failed
    if group.run_when == RUN_AFTER_SUCCESS:
        return not failed
    return True


@dataclass(frozen=True)
class HostExecutor:
    """The groups as host processes of the coordinator, in one temporary directory: the
    historical behaviour of ``run_gate`` and ``run_qa_stages``.

    ``repository`` owns the harness storage of the temporary directory; without it the checkout
    does. A clean checkout is a standalone repository, so its storage is the source repository's.
    """

    repository: Path | None = None
    command_timeout_seconds: float | None = DEFAULT_COMMAND_TIMEOUT_SECONDS

    def run_groups(
        self, groups: Sequence[CommandGroup], checkout: Path, run: GroupContext
    ) -> list[GroupRun]:
        runs: list[GroupRun] = []
        failed = False
        with _command_environment(self.repository or checkout) as env:
            for group in groups:
                if not _runs(group, failed):
                    unreached = [approved_command_text(item) for item in group.commands]
                    runs.append(GroupRun(group, [], unreached, [], True))
                    continue
                ran: list[StageCommand] = []
                unreached = []
                checks: list[dict[str, str]] = []
                _execute_commands(
                    group.commands,
                    checkout,
                    env=env,
                    stop_on_failure=group.stop_on_failure,
                    checks=checks,
                    outputs=run.outputs,
                    started=run.started,
                    stage=ran,
                    group=group.group,
                    unreached=unreached,
                    cold=run.cold,
                    timeout_seconds=self.command_timeout_seconds,
                )
                failed = failed or any(item.exit_code != 0 for item in ran)
                runs.append(GroupRun(group, ran, unreached, checks, False))
        return runs


def _executor(policy: ExecutionPolicy) -> GroupExecutor:
    """The policy's executor of command groups."""
    return policy.executor()


def run_gate(
    commands: list[str | list[str]],
    policy: ExecutionPolicy,
    *,
    stop_on_failure: bool,
    evidence: EvidenceContext | None = None,
) -> GateResult:
    """Выполнить набор команд и вернуть единый очищенный результат, независимый от политики.

    Для clean-room политики (или при заданном ``evidence``) результат несёт и stage evidence:
    раздельные потоки, длительность и упавшие nodeid каждой команды, а недошедшие команды -- как
    ``not_run`` (ADR 0023, раздел 5).
    """
    outputs: list[str] = []
    started: float = time.monotonic()
    group = CommandGroup(QA_STAGE_GATE, commands, RUN_ALWAYS, stop_on_failure)
    with policy.checkout() as checkout:
        (gate,) = _executor(policy).run_groups(
            [group],
            checkout,
            GroupContext(outputs, started, policy.is_cold),
        )
    context = _context(policy, evidence)
    return GateResult(
        checks=gate.checks,
        artifact="\n".join(outputs),
        duration_seconds=time.monotonic() - started,
        evidence=None
        if context is None
        else build_stage_evidence(
            context, _gate_entries(QA_STAGE_GATE, gate.ran, gate.unreached)
        ),
    )


QA_STAGE_PREPARATION = "preparation"
QA_STAGE_ENVIRONMENT_PROBE = "environment-probe"
QA_STAGE_PROJECT_FILE_CHECK = "project-file-check"
QA_STAGE_GATE = "gate"
CODE_CHECKS_STARTED = "started"
CODE_CHECKS_NOT_STARTED = "not_started"
CODE_CHECKS_UNKNOWN = "unknown"
DIAGNOSIS_INFRASTRUCTURE = "infrastructure"
DIAGNOSIS_PROJECT_DEFECT = "project-defect"
DIAGNOSIS_UNKNOWN = "unknown"
DIAGNOSTICS_LIMIT = 1_200

# Log signatures are only corroborating signals. A cause is confirmed by independent facts: the
# project's own environment probes and project-file checks (see ``diagnose``); neither an exit code
# nor a log signature decides a category alone.
_INFRASTRUCTURE_SIGNATURES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "network",
        re.compile(
            r"(?i)temporary failure in name resolution|could not resolve host|"
            r"name or service not known|network is unreachable|connection (?:timed out|reset|refused)|"
            r"tls handshake timeout|read timed out|\b(?:econnreset|etimedout|enotfound|eai_again)\b|"
            r"dns error|failed to lookup address information|"
            r"tunnel error(?:: failed to create underlying connection)?|"
            r"\b50[234]\b[^\n]{0,40}(?:gateway|unavailable|timeout)"
        ),
    ),
    (
        "resource",
        re.compile(
            r"(?i)no space left on device|disk quota exceeded|cannot allocate memory"
        ),
    ),
)
_PROJECT_DEFECT_SIGNATURES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "lock-file-incompatible",
        re.compile(
            r"(?i)lock ?file[^\n]{0,80}(?:out of (?:date|sync)|not up to date|needs to be updated|"
            r"incompatible|mismatch|not consistent)|"
            r"(?:out of sync|not in sync)[^\n]{0,80}lock|"
            r"can only install packages when your package\.json and package-lock\.json|"
            r"(?:poetry|uv|cargo)\.lock[^\n]{0,80}(?:out of date|needs to be updated|not consistent)|"
            r"frozen[- ]lockfile"
        ),
    ),
    (
        "unsatisfiable-requirement",
        re.compile(
            r"(?i)resolutionimpossible|conflicting dependencies|no solution found|"
            r"could not find a version that satisfies"
        ),
    ),
)
_PROJECT_FILE_NAMES = frozenset(
    {
        "package.json",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "pyproject.toml",
        "poetry.lock",
        "uv.lock",
        "pipfile",
        "pipfile.lock",
        "setup.py",
        "setup.cfg",
        "cargo.toml",
        "cargo.lock",
        "go.mod",
        "go.sum",
        "gemfile",
        "gemfile.lock",
        "composer.json",
        "composer.lock",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
    }
)


@dataclass(frozen=True)
class Diagnosis:
    """The cause of a failed preparation command: a confirmed category, or ``unknown``."""

    category: str
    signals: tuple[str, ...]
    basis: str

    def record(self) -> dict[str, object]:
        """The report-ready form of the diagnosis."""
        return {
            "category": self.category,
            "signals": list(self.signals),
            "basis": self.basis,
        }


def _project_file_names(tracked_files: tuple[str, ...]) -> frozenset[str]:
    """The manifest and lock-file base names the candidate actually tracks."""
    names: set[str] = set()
    for path in tracked_files:
        name = path.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if name in _PROJECT_FILE_NAMES or (
            name.startswith("requirements") and name.endswith(".txt")
        ):
            names.add(name)
    return frozenset(names)


def diagnose(
    command: str,
    exit_code: int,
    output: str,
    tracked_files: tuple[str, ...],
    probes: Sequence[StageCommand] = (),
    file_checks: Sequence[StageCommand] = (),
) -> Diagnosis:
    """Classify one failed preparation command from independent facts (pure, no I/O).

    ``probes`` are the project's environment probes (for example a reachability check) and
    ``file_checks`` its offline project-file checks (for example a lock-file consistency check), both
    run after the preparation failure in the same checkout. An infrastructure cause needs a failed
    probe and at least one project-file check, every one of which passes: the environment is shown
    broken while the project's files are shown sound. A project defect needs a failing project-file
    check, or a defect log signature agreeing with a tracked project file the output names. A bare
    non-zero exit, a log keyword alone, an absent probe or any contradiction is ``unknown``; log
    signatures are only recorded as corroboration.
    """
    if exit_code == 0:
        return Diagnosis(
            DIAGNOSIS_UNKNOWN,
            (),
            f"`{command}` succeeded, so there is no failure to classify",
        )
    text = sanitise(output)
    infrastructure = [
        name for name, rule in _INFRASTRUCTURE_SIGNATURES if rule.search(text)
    ]
    defects = [name for name, rule in _PROJECT_DEFECT_SIGNATURES if rule.search(text)]
    lowered = text.lower()
    named = sorted(
        name for name in _project_file_names(tracked_files) if name in lowered
    )
    failed_probes = [item.command for item in probes if item.exit_code != 0]
    failed_checks = [item.command for item in file_checks if item.exit_code != 0]
    sound = bool(file_checks) and not failed_checks
    logged = [f"log:{n}" for n in (*infrastructure, *defects)]
    if infrastructure and defects:
        return Diagnosis(
            DIAGNOSIS_UNKNOWN,
            (f"exit-code:{exit_code}", *logged),
            "the output carries both an infrastructure and a project-defect signature",
        )
    if failed_probes and failed_checks:
        return Diagnosis(
            DIAGNOSIS_UNKNOWN,
            (
                f"exit-code:{exit_code}",
                *(f"environment-probe-failed:{c}" for c in failed_probes),
                *(f"project-file-check-failed:{c}" for c in failed_checks),
                *logged,
            ),
            "an environment probe and a project-file check both failed, so neither cause is isolated",
        )
    if failed_checks:
        return Diagnosis(
            DIAGNOSIS_PROJECT_DEFECT,
            (
                f"exit-code:{exit_code}",
                *(f"project-file-check-failed:{c}" for c in failed_checks),
                *logged,
            ),
            "a project-file check failed while no environment probe did",
        )
    if defects and named and not sound:
        return Diagnosis(
            DIAGNOSIS_PROJECT_DEFECT,
            (
                f"exit-code:{exit_code}",
                *(f"log:{n}" for n in defects),
                *(f"project-file:{n}" for n in named),
            ),
            "a project-defect signature agrees with a tracked project file the output names",
        )
    if failed_probes and sound and not defects:
        return Diagnosis(
            DIAGNOSIS_INFRASTRUCTURE,
            (
                f"exit-code:{exit_code}",
                *(f"environment-probe-failed:{c}" for c in failed_probes),
                f"project-file-checks-passed:{len(file_checks)}",
                *logged,
            ),
            "an environment probe failed while every project-file check passed",
        )
    return Diagnosis(
        DIAGNOSIS_UNKNOWN,
        (
            f"exit-code:{exit_code}",
            *(f"environment-probe-failed:{c}" for c in failed_probes),
            *(f"project-file:{n}" for n in named),
            *logged,
        ),
        "the facts do not confirm one cause; a non-zero exit or a keyword alone is not evidence",
    )


@dataclass(frozen=True)
class QAStagesResult:
    """Per-stage evidence of one QA run: preparation, then the gate, in one clean checkout."""

    stages: list[dict[str, object]]
    gate_checks: list[dict[str, str]]
    artifact: str
    duration_seconds: float
    failed_stage: str | None
    code_checks_started: str
    diagnosis: Diagnosis | None
    evidence: EvidenceBundle | None = None

    def record(self) -> dict[str, object]:
        """The ``qa_stages`` report field."""
        record: dict[str, object] = {
            "stages": self.stages,
            "failed_stage": self.failed_stage,
            "code_checks_started": self.code_checks_started,
        }
        if self.diagnosis is not None:
            record["diagnosis"] = self.diagnosis.record()
        return record


def _diagnostic_tail(output: str) -> str:
    """The sanitised, bounded last lines of a failed stage command's output."""
    lines = [line.rstrip() for line in sanitise(output).splitlines() if line.strip()]
    return "\n".join(lines[-12:])[-DIAGNOSTICS_LIMIT:] or "no output"


def _stage_record(stage: str, item: StageCommand) -> dict[str, object]:
    record: dict[str, object] = {
        "stage": stage,
        "command": item.command,
        "result": "pass" if item.exit_code == 0 else "fail",
        "exit_code": item.exit_code,
    }
    if (
        isinstance(item.duration_ms, int)
        and not isinstance(item.duration_ms, bool)
        and item.duration_ms >= 0
    ):
        record["duration_seconds"] = round(item.duration_ms / 1000.0, 3)
    if item.executed != item.command:
        record["executed_command"] = item.executed
    if item.exit_code != 0:
        record["diagnostics"] = _diagnostic_tail(item.output)
    if item.domain is not None:
        record["domain"] = item.domain
    return record


def _tracked_files(checkout: Path) -> tuple[str, ...]:
    """Files the candidate tracks, or none when Git cannot list them (a log-based defect then stays unknown)."""
    try:
        listed = _run_git(["git", "-C", str(checkout), "ls-files"])
    except GateRunnerError:
        # The diagnosis is only corroboration: losing it must not discard the stage evidence.
        return ()
    return tuple(listed.stdout.splitlines()) if listed.returncode == 0 else ()


def run_qa_stages(
    preparation: Sequence[str | list[str]],
    gate: Sequence[str | list[str]],
    policy: ExecutionPolicy,
    *,
    environment_probes: Sequence[str | list[str]] = (),
    project_file_checks: Sequence[str | list[str]] = (),
    evidence: EvidenceContext | None = None,
) -> QAStagesResult:
    """Run preparation, then the gate, in one checkout, stopping at the first failing stage.

    A failed preparation command stops the run before any gate command starts, so the result states
    that no code check ran; the gate is never recorded as failed. Only then are the environment
    probes and project-file checks run, in the same checkout, to diagnose the failure. The stage
    evidence lists every command of every group: those never reached are ``not_run``.
    """
    outputs: list[str] = []
    started = time.monotonic()
    stages: list[dict[str, object]] = []
    entries: list[tuple[str, StageCommand | None]] = []
    context = _context(policy, evidence)
    groups = [
        CommandGroup(QA_STAGE_PREPARATION, preparation, RUN_ALWAYS, True),
        CommandGroup(
            QA_STAGE_ENVIRONMENT_PROBE, environment_probes, RUN_AFTER_FAILURE, False
        ),
        CommandGroup(
            QA_STAGE_PROJECT_FILE_CHECK, project_file_checks, RUN_AFTER_FAILURE, False
        ),
        CommandGroup(QA_STAGE_GATE, gate, RUN_AFTER_SUCCESS, True),
    ]
    with policy.checkout() as checkout:
        prepared, probed, checked, gated = _executor(policy).run_groups(
            groups,
            checkout,
            GroupContext(outputs, started, policy.is_cold),
        )
        stages.extend(
            _stage_record(QA_STAGE_PREPARATION, item) for item in prepared.ran
        )
        entries.extend(
            _gate_entries(QA_STAGE_PREPARATION, prepared.ran, prepared.unreached)
        )
        broken = next((item for item in prepared.ran if item.exit_code != 0), None)
        if broken is not None:
            for found in (probed, checked):
                entries.extend(_gate_entries(found.group.group, found.ran, ()))
            stages.extend(
                _stage_record(QA_STAGE_ENVIRONMENT_PROBE, i) for i in probed.ran
            )
            stages.extend(
                _stage_record(QA_STAGE_PROJECT_FILE_CHECK, i) for i in checked.ran
            )
            entries.extend(
                _gate_entries(
                    QA_STAGE_GATE, (), [approved_command_text(c) for c in gate]
                )
            )
            return QAStagesResult(
                stages=stages,
                gate_checks=[],
                artifact="\n".join(outputs),
                duration_seconds=time.monotonic() - started,
                failed_stage=QA_STAGE_PREPARATION,
                code_checks_started=CODE_CHECKS_NOT_STARTED,
                diagnosis=diagnose(
                    broken.command,
                    broken.exit_code,
                    broken.output,
                    _tracked_files(checkout),
                    probed.ran,
                    checked.ran,
                ),
                evidence=None
                if context is None
                else build_stage_evidence(context, entries),
            )
        stages.extend(_stage_record(QA_STAGE_GATE, item) for item in gated.ran)
        entries.extend(_gate_entries(QA_STAGE_GATE, gated.ran, gated.unreached))
    failed = any(item.exit_code != 0 for item in gated.ran)
    return QAStagesResult(
        stages=stages,
        gate_checks=gated.checks,
        artifact="\n".join(outputs),
        duration_seconds=time.monotonic() - started,
        failed_stage=QA_STAGE_GATE if failed else None,
        code_checks_started=CODE_CHECKS_STARTED if gated.ran else CODE_CHECKS_UNKNOWN,
        diagnosis=None,
        evidence=None if context is None else build_stage_evidence(context, entries),
    )
