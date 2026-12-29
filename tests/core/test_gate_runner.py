#!/usr/bin/env python3
"""Focused public-contract tests for the shared quality-gate runner."""

from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol, cast
from unittest import mock

import pytest

from harness.storage import storage_path

from harness.errors import HarnessError
from harness.fmea.ids import FmeaId
from harness.gate_runner.gate_runner import (
    CleanRoomPolicy,
    CommandGroup,
    EvidenceContext,
    GroupContext,
    GroupRun,
    approved_command_text,
    GateRunnerError,
    LocalPolicy,
    PlannedStage,
    STAGE_ENV_COLD,
    _clean_room_python,
    diagnose,
    format_evidence_trailer,
    parse_evidence_trailer,
    run_gate,
    StageCommand,
    run_qa_stages,
)


class _RunFn(Protocol):
    """Протокол вызываемого объекта для запуска команд subprocess."""

    def __call__(
        self, command: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        """Выполнить команду subprocess и вернуть результат."""
        ...


class GateRunnerTests(unittest.TestCase):
    """Набор тестов для выполнения проверок (гейтов) через GateRunner."""

    def test_clean_room_python_command_ignores_a_broken_path_launcher(self) -> None:
        """Проверить, что запуск python в clean room игнорирует поврежденный лаунчер из PATH."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=repo,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Gate Runner Test"],
                cwd=repo,
                check=True,
            )
            (repo / "check.py").write_text(
                "print('valid interpreter')\n", encoding="utf-8"
            )
            subprocess.run(["git", "add", "check.py"], cwd=repo, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "test: pin candidate"], cwd=repo, check=True
            )
            candidate = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            broken_bin = root / "broken-bin"
            broken_bin.mkdir()
            broken_python = broken_bin / "python"
            broken_python.write_text("#!/bin/sh\nexit 73\n", encoding="utf-8")
            broken_python.chmod(0o755)
            original_path = os.environ["PATH"]
            self.addCleanup(os.environ.__setitem__, "PATH", original_path)
            os.environ["PATH"] = f"{broken_bin}{os.pathsep}{original_path}"

            result = run_gate(
                [["python", "check.py"]],
                CleanRoomPolicy(repo, candidate),
                stop_on_failure=True,
            )
            string_result = run_gate(
                ["python check.py"],
                CleanRoomPolicy(repo, candidate),
                stop_on_failure=True,
            )

        self.assertEqual(result.checks[0]["result"], "pass")
        self.assertIn("valid interpreter", result.artifact)
        self.assertNotIn("$ python check.py", result.artifact)
        self.assertEqual(string_result.checks[0]["result"], "pass")
        self.assertNotIn("$ python check.py", string_result.artifact)
        # The evidence keeps the approved command verbatim: the coordinator matches checks_run
        # against the brief's verification_commands, not against the interpreter actually used.
        self.assertEqual(result.checks[0]["command"], "python check.py")
        self.assertEqual(string_result.checks[0]["command"], "python check.py")

    def test_local_and_clean_room_return_the_same_sanitised_evidence_shape(
        self,
    ) -> None:
        """Проверить, что локальный и clean-room режимы возвращают одинаковую очищенную структуру подтверждений."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=repo,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Gate Runner Test"], cwd=repo, check=True
            )
            tracked = repo / "candidate.txt"
            tracked.write_text("candidate\n", encoding="utf-8")
            subprocess.run(["git", "add", "candidate.txt"], cwd=repo, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "test: pin candidate"], cwd=repo, check=True
            )
            candidate = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            tracked.write_text("dirty checkout\n", encoding="utf-8")

            command = f"{sys.executable} -c \"from pathlib import Path; print(Path('candidate.txt').read_text().strip()); print('token=visible')\""
            local = run_gate([command], LocalPolicy(repo), stop_on_failure=True)
            clean_room = run_gate(
                [command], CleanRoomPolicy(repo, candidate), stop_on_failure=False
            )

        self.assertEqual(
            [set(check) for check in local.checks],
            [set(check) for check in clean_room.checks],
        )
        self.assertEqual(set(local.checks[0]), {"command", "result", "evidence"})
        self.assertEqual(clean_room.checks[0]["result"], "pass")
        self.assertIn("candidate", clean_room.artifact)
        self.assertNotIn("dirty checkout", clean_room.artifact)
        for result in (local, clean_room):
            self.assertIn("token=<redacted>", result.artifact)
            self.assertNotIn("token=visible", result.artifact)
            self.assertNotIn("token=visible", result.checks[0]["evidence"])

    def test_stops_at_first_failure_when_the_policy_requests_it(self) -> None:
        """Проверить остановку проверок на первой ошибке при включенном stop_on_failure."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            root = Path(temporary)
            failed = f"{sys.executable} -c \"import sys; print('password=visible'); sys.exit(7)\""
            skipped = f"{sys.executable} -c \"print('must not run')\""
            result = run_gate(
                [failed, skipped], LocalPolicy(root), stop_on_failure=True
            )

        self.assertEqual(len(result.checks), 1)
        self.assertEqual(result.checks[0]["result"], "fail")
        self.assertIn("password=<redacted>", result.artifact)
        self.assertNotIn("password=visible", result.artifact)

    def test_clean_room_failures_raise_a_harness_error_with_message_and_remedy(
        self,
    ) -> None:
        """Проверить, что ошибки в clean room вызывают HarnessError с сообщением и рекомендацией."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=repo,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Gate Runner Test"], cwd=repo, check=True
            )
            (repo / "candidate.txt").write_text("candidate\n", encoding="utf-8")
            subprocess.run(["git", "add", "candidate.txt"], cwd=repo, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "test: pin candidate"], cwd=repo, check=True
            )
            candidate_commit = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            unknown_commit = "0" * 40
            abbreviated_commit = candidate_commit[:12]

            for candidate, expected_message, carrier in (
                (unknown_commit, "is not a commit in", "message"),
                (
                    abbreviated_commit,
                    "clean QA checkout HEAD does not match the pinned candidate commit",
                    "remedy",
                ),
            ):
                with self.subTest(candidate=candidate):
                    with self.assertRaises(GateRunnerError) as raised:
                        run_gate(
                            ["true"],
                            CleanRoomPolicy(repo, candidate),
                            stop_on_failure=True,
                        )
                    self.assertIsInstance(raised.exception, HarnessError)
                    self.assertIn(expected_message, raised.exception.message)
                    self.assertIn(candidate, getattr(raised.exception, carrier))

    def test_dirty_clean_room_worktree_raises_with_a_status_specific_remedy(
        self,
    ) -> None:
        """Проверить, что измененное рабочее дерево clean room вызывает ошибку со специфичной рекомендацией."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            subprocess.run(
                ["git", "config", "user.email", "test@example.invalid"],
                cwd=repo,
                check=True,
            )
            subprocess.run(
                ["git", "config", "user.name", "Gate Runner Test"], cwd=repo, check=True
            )
            (repo / "candidate.txt").write_text("candidate\n", encoding="utf-8")
            subprocess.run(["git", "add", "candidate.txt"], cwd=repo, check=True)
            subprocess.run(
                ["git", "commit", "-qm", "test: pin candidate"], cwd=repo, check=True
            )
            candidate_commit = subprocess.run(
                ["git", "rev-parse", "HEAD"],
                cwd=repo,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.strip()
            real_run = cast(_RunFn, subprocess.run)

            def fake_status(status_result: subprocess.CompletedProcess[str]) -> _RunFn:
                """Создать функцию для имитации статуса git через subprocess.run."""

                def run(
                    command: list[str], **kwargs: object
                ) -> subprocess.CompletedProcess[str]:
                    """Обработчик команд для подмены результата git status."""
                    if "status" in command:
                        return status_result
                    return real_run(command, **kwargs)

                return run

            for status_result, expected_remedy in (
                (
                    subprocess.CompletedProcess([], 128, stdout="", stderr="fatal"),
                    "inspect the 'git status' error above and fix the repository before retrying",
                ),
                (
                    subprocess.CompletedProcess(
                        [], 0, stdout="?? stray.txt\n", stderr=""
                    ),
                    "RCA phase of the diagnosing-bugs skill",
                ),
            ):
                with self.subTest(returncode=status_result.returncode):
                    with (
                        mock.patch(
                            "subprocess.run", side_effect=fake_status(status_result)
                        ),
                        self.assertRaises(GateRunnerError) as raised,
                    ):
                        run_gate(
                            ["true"],
                            CleanRoomPolicy(repo, candidate_commit),
                            stop_on_failure=True,
                        )
                    self.assertIn(
                        "clean QA checkout contains mutable files",
                        raised.exception.message,
                    )
                    self.assertIn(expected_remedy, raised.exception.remedy)
                    self.assertNotIn("worktree", raised.exception.remedy)

    def test_clean_room_python_prefers_harness_venv_over_root_venv(self) -> None:
        """Проверить, что clean room python отдает предпочтение .harness/.venv перед корневым .venv."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            checkout = Path(temporary) / "checkout"
            checkout.mkdir()

            # Create .harness/.venv/bin/python (the contract path)
            harness_python = checkout / ".harness" / ".venv" / "bin" / "python"
            harness_python.parent.mkdir(parents=True)
            harness_python.write_text(
                "#!/bin/sh\necho harness-venv\n", encoding="utf-8"
            )
            harness_python.chmod(0o755)

            with mock.patch("harness.gate_runner.gate_runner.sys") as mock_sys:
                mock_sys.platform = "linux"
                mock_sys.executable = "/nonexistent/python3"
                result = _clean_room_python(checkout)
            self.assertEqual(result, harness_python)

    def test_clean_room_python_does_not_use_root_level_venv(self) -> None:
        """Проверить, что clean room python не использует корневой .venv каталога checkout."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            checkout = Path(temporary) / "checkout"
            checkout.mkdir()

            # Create ONLY root-level .venv (the WRONG path)
            wrong_python = checkout / ".venv" / "bin" / "python"
            wrong_python.parent.mkdir(parents=True)
            wrong_python.write_text("#!/bin/sh\necho wrong\n", encoding="utf-8")
            wrong_python.chmod(0o755)

            # With no .harness/.venv, should fall back to sys.executable, not root .venv
            result = _clean_room_python(checkout)
            self.assertNotEqual(
                result,
                wrong_python,
                "must not use root-level .venv — contract is .harness/.venv",
            )

    def test_clean_room_python_resolves_windows_path_under_harness_venv(self) -> None:
        """Проверить определение пути к python.exe на платформе Windows внутри .harness/.venv."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            checkout = Path(temporary) / "checkout"
            checkout.mkdir()

            win_python = checkout / ".harness" / ".venv" / "Scripts" / "python.exe"
            win_python.parent.mkdir(parents=True)
            win_python.write_text("fake", encoding="utf-8")

            with mock.patch("harness.gate_runner.gate_runner.sys") as mock_sys:
                mock_sys.platform = "win32"
                mock_sys.executable = "/nonexistent/python3"
                result = _clean_room_python(checkout)

            self.assertEqual(result, win_python)

    def test_clean_room_policy_rejects_invalid_candidate_commit(self) -> None:
        """Проверить отклонение некорректного хэша коммита-кандидата в CleanRoomPolicy."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            for invalid in ("-v", "not-a-hex-sha", "", 123):
                with self.subTest(invalid=invalid):
                    policy = CleanRoomPolicy(repo, cast(str, invalid))
                    with self.assertRaises(GateRunnerError) as raised:
                        with policy.checkout():
                            pass
                    self.assertIn(
                        "candidate_commit must be a hexadecimal commit SHA",
                        raised.exception.message,
                    )


if __name__ == "__main__":
    unittest.main()


def test_command_log_round_trips_between_writer_and_reader() -> None:
    """Проверить согласованность записи и последующего парсинга лога команд QA."""
    from harness.gate_runner.gate_runner import format_command_log, parse_command_log

    log = format_command_log("make test", 0, "ok") + format_command_log(
        "make lint", 2, "E1\nE2"
    )

    assert parse_command_log(log.splitlines()) == [("make test", 0), ("make lint", 2)]


def test_command_log_keeps_a_multiline_command_as_one_block() -> None:
    """A command with a line break is one block and comes back as the string it was."""
    import shlex

    from harness.gate_runner.gate_runner import format_command_log, parse_command_log

    commands = [
        "make check_all",
        shlex.join(["bash", "-c", "set -u\nexit 0", "ticket-diff-tests"]),
        "printf 'a\r\nb'\n",
        "echo one two",
    ]
    log = "".join(format_command_log(command, 0, "ok") for command in commands)

    assert parse_command_log(log.splitlines()) == [(command, 0) for command in commands]


def test_command_log_keeps_the_format_of_a_single_line_command() -> None:
    """A one-line command is written verbatim, and a log of the earlier format reads the same."""
    from harness.gate_runner.gate_runner import format_command_log, parse_command_log

    # A backslash followed by `n` is two characters of one line, not a line break.
    literal = r"printf 'a\nb' \"quoted\""
    earlier = f"$ make check_all\nexit_code=0\nok\n$ {literal}\nexit_code=3\nE1\n"

    assert format_command_log("make check_all", 0, "ok") + format_command_log(
        literal, 3, "E1"
    ) == (earlier)
    assert parse_command_log(earlier.splitlines()) == [
        ("make check_all", 0),
        (literal, 3),
    ]


def _committed_repo(root: Path) -> tuple[Path, str]:
    repo = root / "repo"
    repo.mkdir()
    for command in (
        ["git", "init", "-q"],
        ["git", "config", "user.email", "test@example.invalid"],
        ["git", "config", "user.name", "Gate Runner Test"],
    ):
        subprocess.run(command, cwd=repo, check=True)
    (repo / "candidate.txt").write_text("candidate\n", encoding="utf-8")
    subprocess.run(["git", "add", "candidate.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "test: pin"], cwd=repo, check=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    return repo, head


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="a privileged process is not denied by file permissions",
)
@pytest.mark.skipif(
    os.name == "nt", reason="Windows does not deny writes by POSIX mode bits"
)
def test_an_unwritable_checkout_storage_is_a_gate_error_not_an_os_error(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    harness = repo / ".harness"
    harness.mkdir()
    harness.chmod(0o555)
    try:
        with pytest.raises(GateRunnerError) as raised:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    finally:
        harness.chmod(0o755)
    assert "could not prepare clean QA checkout storage" in raised.value.message
    assert raised.value.remedy.startswith("environment refusal:")
    assert "write access" in raised.value.remedy


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="a privileged process is not denied by file permissions",
)
@pytest.mark.skipif(
    os.name == "nt", reason="Windows does not deny writes by POSIX mode bits"
)
def test_a_read_only_git_worktrees_directory_still_gives_a_clean_checkout(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    registry = repo / ".git" / "worktrees"
    registry.mkdir()
    registry.chmod(0o555)
    try:
        result = run_gate(
            ["git rev-parse HEAD"], CleanRoomPolicy(repo, head), stop_on_failure=True
        )
        assert list(registry.iterdir()) == []
    finally:
        registry.chmod(0o755)
    assert result.passed
    runs = storage_path(repo, "runs", "qa")
    assert list(runs.iterdir()) == []


def _git_step_answering(
    step: str, completed: subprocess.CompletedProcess[str]
) -> _RunFn:
    real_run = cast(_RunFn, subprocess.run)

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[0] == "git" and step in command:
            return completed
        return real_run(command, **kwargs)

    return run


@pytest.mark.parametrize("step", ["init", "fetch", "checkout"])
@pytest.mark.parametrize(
    "stderr",
    [
        "fatal: could not create directory: Permission denied",
        "error: unable to write file: Read-only file system",
        "fatal: Operation not permitted",
    ],
)
def test_a_refused_write_of_the_checkout_is_an_environment_refusal_with_an_operator_command(
    tmp_path: Path, step: str, stderr: str
) -> None:
    repo, head = _committed_repo(tmp_path)
    refused = subprocess.CompletedProcess(["git"], 128, stdout="", stderr=stderr)
    with mock.patch(
        "harness.gate_runner.gate_runner.subprocess.run",
        side_effect=_git_step_answering(step, refused),
    ):
        with pytest.raises(GateRunnerError) as raised:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    runs = storage_path(repo, "runs", "qa")
    assert raised.value.remedy.startswith("environment refusal:")
    assert str(runs) in raised.value.message
    assert "test -w" in raised.value.remedy
    assert "outside the sandbox" in raised.value.remedy
    assert list(runs.iterdir()) == []


def test_an_unknown_candidate_commit_is_a_repository_or_candidate_problem(
    tmp_path: Path,
) -> None:
    repo, _head = _committed_repo(tmp_path)
    unknown = "0" * 40
    with pytest.raises(GateRunnerError) as raised:
        run_gate(["true"], CleanRoomPolicy(repo, unknown), stop_on_failure=True)
    assert raised.value.fmea is FmeaId.QA_CANDIDATE_COMMIT_MISSING
    assert unknown in raised.value.message
    assert "environment refusal" not in raised.value.remedy


def test_a_git_error_without_a_refused_write_is_a_repository_or_candidate_problem(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    broken = subprocess.CompletedProcess(
        ["git"], 128, stdout="", stderr="fatal: bad object refs/heads/broken"
    )
    with mock.patch(
        "harness.gate_runner.gate_runner.subprocess.run",
        side_effect=_git_step_answering("fetch", broken),
    ):
        with pytest.raises(GateRunnerError) as raised:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    assert "could not create clean QA checkout (fetch)" in raised.value.message
    assert raised.value.remedy.startswith("repository or candidate problem:")
    assert head in raised.value.remedy


def test_an_unwritable_alternates_file_is_an_environment_refusal(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    with mock.patch(
        "pathlib.Path.write_bytes", side_effect=PermissionError("Permission denied")
    ):
        with pytest.raises(GateRunnerError) as raised:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    assert "(alternates)" in raised.value.message
    assert raised.value.remedy.startswith("environment refusal:")
    assert "objects" in raised.value.message


def test_an_unlaunchable_git_is_a_gate_error_and_leaves_no_checkout_directory(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    with mock.patch(
        "harness.gate_runner.gate_runner.subprocess.run",
        side_effect=FileNotFoundError("git"),
    ):
        with pytest.raises(GateRunnerError) as raised:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    assert "could not run Git" in raised.value.message
    runs = storage_path(repo, "runs", "qa")
    assert not runs.is_dir() or list(runs.iterdir()) == []


def _py(code: str) -> str:
    return f'{sys.executable} -c "{code}"'


def test_qa_stages_run_preparation_then_the_gate_in_one_clean_checkout(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    result = run_qa_stages(
        [_py("open('prepared.txt','w').write('x')")],
        [_py("import os; print(os.path.exists('prepared.txt'))")],
        CleanRoomPolicy(repo, head),
    )

    assert result.failed_stage is None
    assert result.code_checks_started == "started"
    assert [(stage["stage"], stage["result"]) for stage in result.stages] == [
        ("preparation", "pass"),
        ("gate", "pass"),
    ]
    # The gate saw the file the preparation wrote: both ran in the same checkout.
    assert "True" in result.artifact
    assert [check["result"] for check in result.gate_checks] == ["pass"]
    assert not (repo / "prepared.txt").exists()


def test_a_failed_preparation_stops_before_the_gate_and_records_no_code_check(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    result = run_qa_stages(
        [
            _py(
                "import sys; print('curl: Could not resolve host: registry.example', "
                "file=sys.stderr); sys.exit(6)"
            ),
            _py("print('second preparation must not run')"),
        ],
        [_py("print('gate must not run')")],
        CleanRoomPolicy(repo, head),
    )

    assert result.failed_stage == "preparation"
    assert result.code_checks_started == "not_started"
    assert result.gate_checks == []
    assert len(result.stages) == 1
    assert result.stages[0]["exit_code"] == 6
    assert "Could not resolve host" in str(result.stages[0]["diagnostics"])
    assert "must not run" not in result.artifact
    assert result.diagnosis is not None
    # The log signature is only corroboration: with no probe, nothing confirms the cause.
    assert result.diagnosis.category == "unknown"


def test_a_failed_probe_with_sound_project_files_confirms_infrastructure(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    result = run_qa_stages(
        [_py("import sys; sys.exit(1)")],
        [_py("print('gate must not run')")],
        CleanRoomPolicy(repo, head),
        environment_probes=[_py("import sys; sys.exit(7)")],
        project_file_checks=[_py("print('lock is consistent')")],
    )

    assert [(s["stage"], s["result"]) for s in result.stages] == [
        ("preparation", "fail"),
        ("environment-probe", "fail"),
        ("project-file-check", "pass"),
    ]
    assert result.failed_stage == "preparation"
    assert result.code_checks_started == "not_started"
    assert result.diagnosis is not None
    assert result.diagnosis.category == "infrastructure"
    assert "lock is consistent" in result.artifact
    assert "gate must not run" not in result.artifact


def test_probes_and_file_checks_do_not_run_when_preparation_passes(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    result = run_qa_stages(
        [_py("print('ready')")],
        [_py("print('gate')")],
        CleanRoomPolicy(repo, head),
        environment_probes=[_py("print('probe must not run')")],
        project_file_checks=[_py("print('check must not run')")],
    )

    assert [s["stage"] for s in result.stages] == ["preparation", "gate"]
    assert "must not run" not in result.artifact


def test_a_failing_gate_command_keeps_the_gate_stage_failure(tmp_path: Path) -> None:
    repo, head = _committed_repo(tmp_path)
    result = run_qa_stages(
        [],
        [_py("import sys; sys.exit(3)"), _py("print('skipped')")],
        CleanRoomPolicy(repo, head),
    )

    assert result.failed_stage == "gate"
    assert result.code_checks_started == "started"
    assert result.diagnosis is None
    assert [check["result"] for check in result.gate_checks] == ["fail"]
    assert result.record()["failed_stage"] == "gate"


def test_qa_commands_keep_temporary_data_in_the_harness_storage(tmp_path: Path) -> None:
    repo, head = _committed_repo(tmp_path)
    seen = tmp_path / "seen"
    record = "import os,sys; open(sys.argv[1],'w').write(os.environ['TMPDIR']+'|'+os.environ['GIT_CEILING_DIRECTORIES'])"
    command = [sys.executable, "-c", record, str(seen)]
    result = run_qa_stages([command], [command], CleanRoomPolicy(repo, head))

    assert result.failed_stage is None
    directory, ceilings = seen.read_text().split("|")
    runs = storage_path(repo, "runs", "qa")
    assert Path(directory).parent == runs
    assert Path(directory).name.startswith("tmp-")
    assert directory in ceilings.split(os.pathsep)
    assert not Path(directory).exists()
    assert list(runs.iterdir()) == []


def test_stage_diagnostics_are_sanitised_and_bounded(tmp_path: Path) -> None:
    result = run_qa_stages(
        [_py("import sys; print('x' * 5000); print('token=visible'); sys.exit(1)")],
        [],
        LocalPolicy(tmp_path),
    )

    diagnostics = str(result.stages[0]["diagnostics"])
    assert "token=<redacted>" in diagnostics
    assert "token=visible" not in diagnostics
    assert len(diagnostics) <= 1_200


LOCK_FILES = ("package.json", "package-lock.json", "src/app.py")


def _fact(command: str, exit_code: int) -> StageCommand:
    return StageCommand(command, command, exit_code, "")


OUTAGE = "npm ERR! network request failed: getaddrinfo EAI_AGAIN registry.npmjs.org"
LOCK_MISMATCH = (
    "npm ERR! `npm ci` can only install packages when your package.json and "
    "package-lock.json are in sync"
)


def test_diagnose_confirms_infrastructure_from_a_failed_probe_and_sound_project_files() -> (
    None
):
    diagnosis = diagnose(
        "npm ci",
        1,
        OUTAGE,
        LOCK_FILES,
        [_fact("curl -sI https://registry.npmjs.org", 6)],
        [_fact("npm ls --package-lock-only", 0)],
    )
    assert diagnosis.category == "infrastructure"
    assert "environment-probe-failed:curl -sI https://registry.npmjs.org" in (
        diagnosis.signals
    )
    assert "project-file-checks-passed:1" in diagnosis.signals


def test_diagnose_never_confirms_infrastructure_from_the_log_alone() -> None:
    # The finding's cases: a keyword plus no named project file is no independent fact.
    assert diagnose("uv sync", 1, "Connection refused", ()).category == "unknown"
    assert diagnose("make deps", 2, "ECONNRESET", ("Makefile",)).category == "unknown"
    typo = "npm ERR! getaddrinfo ENOTFOUND registry.typo-example.com"
    assert diagnose("npm ci", 1, typo, LOCK_FILES).category == "unknown"
    # A failed probe without a passing project-file check does not isolate the cause either.
    probe = [_fact("curl registry", 6)]
    assert diagnose("npm ci", 1, OUTAGE, LOCK_FILES, probe).category == "unknown"
    # Nor does a passing probe with only a log signature.
    assert (
        diagnose(
            "npm ci",
            1,
            OUTAGE,
            LOCK_FILES,
            [_fact("curl registry", 0)],
            [_fact("c", 0)],
        ).category
        == "unknown"
    )


def test_diagnose_routes_a_failing_project_file_check_to_a_project_defect() -> None:
    diagnosis = diagnose("uv sync", 1, "", (), [], [_fact("uv lock --check", 1)])
    assert diagnosis.category == "project-defect"
    assert "project-file-check-failed:uv lock --check" in diagnosis.signals


def test_diagnose_treats_both_a_failed_probe_and_a_failed_check_as_unknown() -> None:
    diagnosis = diagnose(
        "npm ci",
        1,
        OUTAGE,
        LOCK_FILES,
        [_fact("curl registry", 6)],
        [_fact("npm ls", 1)],
    )
    assert diagnosis.category == "unknown"


def test_diagnose_confirms_a_project_defect_only_with_a_tracked_project_file() -> None:
    confirmed = diagnose("npm ci", 1, LOCK_MISMATCH, LOCK_FILES)
    assert confirmed.category == "project-defect"
    assert "project-file:package-lock.json" in confirmed.signals

    # The same words with no tracked project file to back them confirm nothing.
    assert diagnose("npm ci", 1, LOCK_MISMATCH, ("src/app.py",)).category == "unknown"


def test_diagnose_never_decides_from_an_exit_code_or_a_keyword_alone() -> None:
    assert diagnose("make setup", 2, "", LOCK_FILES).category == "unknown"
    assert (
        diagnose("make setup", 1, "something failed", LOCK_FILES).category == "unknown"
    )
    # A bare keyword with no matching signature is not evidence either.
    assert diagnose("make setup", 1, "network", LOCK_FILES).category == "unknown"


def test_diagnose_treats_contradicting_signals_as_unknown() -> None:
    mixed = "Could not resolve host\nlockfile is out of date"
    assert diagnose("uv sync", 1, mixed, LOCK_FILES).category == "unknown"
    # A log defect that a passing project-file check contradicts is not a confirmed defect.
    assert (
        diagnose(
            "npm ci", 1, LOCK_MISMATCH, LOCK_FILES, [], [_fact("npm ls", 0)]
        ).category
        == "unknown"
    )
    # An outage signature next to a named tracked project file is not an outage proof.
    implicated = "Connection timed out while reading package-lock.json"
    assert diagnose("npm ci", 1, implicated, LOCK_FILES).category == "unknown"


@pytest.mark.parametrize(
    "output",
    [
        "error: Failed to fetch\n  Caused by: dns error: failed to lookup address information: Try again",
        "Caused by: tunnel error: failed to create underlying connection",
        "Caused by: tunnel error",
    ],
)
def test_diagnose_recognises_uv_rust_dns_and_tunnel_signatures_fail_closed(
    output: str,
) -> None:
    unconfirmed = diagnose("make bootstrap", 2, output, ("pyproject.toml", "uv.lock"))
    assert unconfirmed.category == "unknown"
    assert "log:network" in unconfirmed.signals

    confirmed = diagnose(
        "make bootstrap",
        2,
        output,
        ("pyproject.toml", "uv.lock"),
        [_fact("probe egress", 6)],
        [_fact("uv lock --offline --check", 0)],
    )
    assert confirmed.category == "infrastructure"
    assert "log:network" in confirmed.signals


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell operator syntax")
@pytest.mark.parametrize("operator", ["&&", ";"])
def test_a_python_string_command_keeps_its_shell_operators(
    tmp_path: Path, operator: str
) -> None:
    """A rewritten Python launcher must not swallow the rest of the shell command as its argv."""
    result = run_gate(
        [f"python -c \"print('first')\" {operator} echo $((40 + 2))"],
        LocalPolicy(tmp_path),
        stop_on_failure=True,
    )

    output_lines = result.artifact.splitlines()
    assert result.passed
    assert "first" in output_lines
    assert "42" in output_lines
    assert not output_lines[0].startswith("$ python ")


def _git_failing_run(failing: str, error: BaseException) -> _RunFn:
    """Return a subprocess.run stand-in that fails only the Git subcommand named by `failing`."""
    real_run = cast(_RunFn, subprocess.run)

    def run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        if command[0] == "git" and failing in command:
            raise error
        return real_run(command, **kwargs)

    return run


def test_a_hung_git_is_a_gate_error_and_leaves_no_checkout_directory(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    with mock.patch(
        "harness.gate_runner.gate_runner.subprocess.run",
        side_effect=_git_failing_run("fetch", subprocess.TimeoutExpired(["git"], 300)),
    ):
        with pytest.raises(GateRunnerError) as raised:
            run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    assert "did not finish within" in raised.value.message
    assert "held Git lock" in raised.value.remedy
    runs = storage_path(repo, "runs", "qa")
    assert not runs.is_dir() or list(runs.iterdir()) == []


def _worktree_list(repo: Path) -> str:
    return subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_a_clean_run_registers_no_git_worktree_and_leaves_no_checkout_directory(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    before = _worktree_list(repo)
    result = run_gate(["true"], CleanRoomPolicy(repo, head), stop_on_failure=True)
    assert result.passed
    assert _worktree_list(repo) == before
    assert not (repo / ".git" / "worktrees").exists()
    assert list(storage_path(repo, "runs", "qa").iterdir()) == []


def test_alternates_uses_lf_even_when_text_writes_translate_newlines(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    original = Path.write_text

    def windows_text_write(
        path: Path,
        data: str,
        encoding: str | None = None,
        errors: str | None = None,
        newline: str | None = None,
    ) -> int:
        if path.name == "alternates":
            data = data.replace("\n", "\r\n")
        return original(path, data, encoding=encoding, errors=errors, newline=newline)

    with mock.patch.object(Path, "write_text", windows_text_write):
        with CleanRoomPolicy(repo, head).checkout() as checkout:
            alternates = (checkout / ".git/objects/info/alternates").read_bytes()
            assert alternates == (str(repo / ".git/objects") + "\n").encode("utf-8")


def test_clean_checkout_removes_read_only_files(tmp_path: Path) -> None:
    repo, head = _committed_repo(tmp_path)
    with CleanRoomPolicy(repo, head).checkout() as checkout:
        read_only = checkout / "read-only"
        read_only.write_text("data", encoding="utf-8")
        read_only.chmod(stat.S_IREAD)
    assert list(storage_path(repo, "runs", "qa").iterdir()) == []


@pytest.mark.fmea
@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="a privileged process is not denied by file permissions",
)
@pytest.mark.skipif(
    os.name == "nt", reason="Windows does not deny deletes by POSIX mode bits"
)
def test_clean_checkout_removes_a_read_only_directory_with_read_only_files(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    runs = storage_path(repo, "runs", "qa")
    try:
        with CleanRoomPolicy(repo, head).checkout() as checkout:
            snapshot = checkout / "resource-snapshot"
            snapshot.mkdir()
            provenance = snapshot / "provenance.json"
            provenance.write_text("{}", encoding="utf-8")
            provenance.chmod(0o444)
            snapshot.chmod(0o555)
    finally:
        # Let pytest remove tmp_path even when the cleanup under test left the tree behind.
        for directory, _, _ in os.walk(runs):
            os.chmod(directory, 0o700)
    assert list(runs.iterdir()) == []


def test_the_clean_checkout_is_a_detached_candidate_with_the_source_refs(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    subprocess.run(
        ["git", "update-ref", "refs/remotes/origin/main", head], cwd=repo, check=True
    )
    (repo / "candidate.txt").write_text("unreferenced\n", encoding="utf-8")
    subprocess.run(["git", "add", "candidate.txt"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "test: unreferenced"], cwd=repo, check=True)
    candidate = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    subprocess.run(["git", "reset", "-q", "--hard", head], cwd=repo, check=True)
    seen = tmp_path / "seen"
    probe = (
        "import subprocess,sys; g=lambda *a: subprocess.run(['git',*a],capture_output=True,text=True); "
        "open(sys.argv[1],'w').write('|'.join([g('rev-parse','HEAD').stdout.strip(), "
        "str(g('symbolic-ref','-q','HEAD').returncode), g('merge-base','HEAD','origin/main').stdout.strip(), "
        "g('status','--porcelain','--untracked-files=all').stdout, open('candidate.txt').read().strip()]))"
    )
    result = run_gate(
        [[sys.executable, "-c", probe, str(seen)]],
        CleanRoomPolicy(repo, candidate),
        stop_on_failure=True,
    )
    assert result.passed
    resolved, symbolic, merge_base, status, content = seen.read_text().split("|")
    assert resolved == candidate
    assert symbolic == "1"
    assert merge_base == head
    assert status == ""
    assert content == "unreferenced"


def test_the_clean_checkout_of_a_shallow_clone_keeps_its_history_walkable(
    tmp_path: Path,
) -> None:
    source, _ = _committed_repo(tmp_path)
    (source / "candidate.txt").write_text("second\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "test: second"], cwd=source, check=True)
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", source.as_uri(), str(shallow)],
        check=True,
    )
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=shallow,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert (shallow / ".git" / "shallow").is_file()
    result = run_gate(
        ["git log --oneline", "git fsck --connectivity-only"],
        CleanRoomPolicy(shallow, head),
        stop_on_failure=True,
    )
    assert result.passed, result


def test_an_unlaunchable_git_during_diagnosis_keeps_the_stage_evidence(
    tmp_path: Path,
) -> None:
    with mock.patch(
        "harness.gate_runner.gate_runner.subprocess.run",
        side_effect=_git_failing_run("ls-files", FileNotFoundError("git")),
    ):
        result = run_qa_stages(
            [_py("import sys; sys.exit(1)")],
            [_py("print('gate')")],
            LocalPolicy(tmp_path),
        )
    assert result.failed_stage == "preparation"
    assert result.code_checks_started == "not_started"
    assert result.diagnosis is not None
    assert result.diagnosis.category == "unknown"


# --- stage evidence of every command (ADR 0023, section 5) ---------------------------------------

_JUNIT_WRITER = (
    "import os, sys; open(os.environ['HARNESS_STAGE_JUNIT_XML'], 'w').write("
    "'<testsuites><testsuite>"
    '<testcase classname="tests.test_x" name="test_a[1]"><failure message="m"/></testcase>'
    '<testcase classname="tests.test_x.TestK" name="test_b"><error message="m"/></testcase>'
    '<testcase classname="tests.test_x" name="test_ok"/>'
    "</testsuite></testsuites>'); sys.exit(1)"
)


def test_every_command_records_separate_streams_exit_code_and_duration(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    command = _py(
        "import sys; print('to-out'); print('token=visible'); print('to-err', file=sys.stderr)"
    )

    result = run_gate([command], CleanRoomPolicy(repo, head), stop_on_failure=True)

    assert result.evidence is not None
    stage = result.evidence.document.stages[0]
    assert (stage.stage_id, stage.result, stage.exit_code) == ("gate-1", "pass", 0)
    assert stage.candidate_sha == head and stage.duration_ms >= 0
    assert stage.stdout is not None and stage.stderr is not None
    assert stage.stdout.sha256 != stage.stderr.sha256
    out, err = (result.evidence.files[ref.path] for ref in (stage.stdout, stage.stderr))
    assert "to-out" in out and "to-err" not in out
    assert "to-err" in err and "to-out" not in err
    assert "token=<redacted>" in out and "token=visible" not in out
    for ref in (stage.stdout, stage.stderr):
        text = result.evidence.files[ref.path]
        assert hashlib.sha256(text.encode("utf-8")).hexdigest() == ref.sha256
        assert ref.path == f"qa-artifacts/{ref.sha256}.{ref.path.split('.')[-2]}.txt"


def test_a_command_the_run_never_reached_is_not_run(tmp_path: Path) -> None:
    repo, head = _committed_repo(tmp_path)

    result = run_gate(
        [_py("import sys; sys.exit(3)"), _py("print('skipped')"), _py("print('x')")],
        CleanRoomPolicy(repo, head),
        stop_on_failure=True,
    )

    assert result.evidence is not None
    stages = result.evidence.document.stages
    assert [(s.stage_id, s.result) for s in stages] == [
        ("gate-1", "fail"),
        ("gate-2", "not_run"),
        ("gate-3", "not_run"),
    ]
    assert stages[0].exit_code == 3
    assert stages[1].exit_code is None and stages[1].stdout is None


def test_failed_nodeids_come_from_the_junit_report_the_command_wrote(
    tmp_path: Path,
) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("", encoding="utf-8")

    result = run_gate(
        [[sys.executable, "-c", _JUNIT_WRITER]],
        LocalPolicy(tmp_path),
        stop_on_failure=True,
        evidence=EvidenceContext("a" * 40),
    )

    assert result.evidence is not None
    stage = result.evidence.document.stages[0]
    assert stage.result == "fail"
    assert stage.failed_nodeids == (
        "tests/test_x.py::test_a[1]",
        "tests/test_x.py::TestK::test_b",
    )


def test_a_planned_gate_command_records_the_plan_selection_and_explicit_nodeids(
    tmp_path: Path,
) -> None:
    context = EvidenceContext(
        "a" * 40,
        planned=(
            PlannedStage("gate-1", "pytest", "ticket-diff", ("tests/test_x.py",)),
        ),
        unselected=(PlannedStage("no-tests-in-diff", "pytest", "ticket-diff"),),
    )

    result = run_gate(
        [[sys.executable, "-c", "pass"], [sys.executable, "-c", "pass"]],
        LocalPolicy(tmp_path),
        stop_on_failure=True,
        evidence=context,
    )

    assert result.evidence is not None
    stages = result.evidence.document.stages
    assert [(s.stage_id, s.kind, s.selection, s.nodeids) for s in stages] == [
        ("gate-1", "pytest", "ticket-diff", ("tests/test_x.py",)),
        ("gate-2", "custom", "full", None),
        ("no-tests-in-diff", "pytest", "ticket-diff", ()),
    ]
    assert [s.result for s in stages] == ["pass", "pass", "not_run"]
    skipped = stages[-1]
    assert (
        skipped.exit_code is None and skipped.stdout is None and skipped.stderr is None
    )


def test_a_run_without_a_plan_selection_keeps_the_evidence_it_always_had(
    tmp_path: Path,
) -> None:
    result = run_gate(
        [[sys.executable, "-c", "pass"]],
        LocalPolicy(tmp_path),
        stop_on_failure=True,
        evidence=EvidenceContext("a" * 40),
    )

    assert result.evidence is not None
    (stage,) = result.evidence.document.stages
    assert (stage.kind, stage.selection, stage.nodeids) == ("custom", "full", None)
    assert "nodeids" not in stage.to_json()


_RECORD_ENV = (
    "import os,sys; open(sys.argv[1],'a').write("
    "os.environ.get('HARNESS_VERIFY_COLD','-')+'|'+os.environ['HARNESS_STAGE_JUNIT_XML']+'\\n')"
)


def test_the_clean_room_gate_is_marked_cold_and_each_command_has_its_own_junit_path(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)
    seen = tmp_path / "seen"
    command = [sys.executable, "-c", _RECORD_ENV, str(seen)]

    run_gate([command, command], CleanRoomPolicy(repo, head), stop_on_failure=True)

    first, second = (line.split("|") for line in seen.read_text().splitlines())
    assert first[0] == second[0] == "1"
    assert first[1] != second[1] and first[1].endswith(".junit.xml")


_OPEN_CACHE = (
    "import os,sys; sys.path.insert(0, sys.argv[2]); from pathlib import Path; "
    "from scripts.verification.cache import open_cache; "
    "open(sys.argv[1],'w').write(str(open_cache(Path(sys.argv[3]), os.environ).directory))"
)


def test_a_local_run_through_the_bounded_wrapper_is_not_cold_and_may_use_the_worktree_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The test itself may run inside a cold clean-room QA run, whose mark every child inherits;
    # this test is about what a local run adds, so it starts from a caller that is not cold.
    monkeypatch.delenv(STAGE_ENV_COLD, raising=False)
    repo, _ = _committed_repo(tmp_path)
    seen = tmp_path / "seen"
    source = Path(__file__).resolve().parents[2]

    result = run_gate(
        [[sys.executable, "-c", _OPEN_CACHE, str(seen), str(source), str(repo)]],
        LocalPolicy(repo),
        stop_on_failure=True,
    )

    assert result.passed, result.checks
    assert Path(seen.read_text()).is_dir()


def test_a_local_run_inside_a_cold_clean_room_run_stays_cold_and_refuses_the_worktree_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The environment a clean-room QA run gives its commands: a nested local gate run, such as
    # the bounded wrapper, must not escape the cold mark of the QA run that started it.
    monkeypatch.setenv(STAGE_ENV_COLD, "1")
    repo, _ = _committed_repo(tmp_path)
    seen = tmp_path / "seen"
    source = Path(__file__).resolve().parents[2]

    result = run_gate(
        [[sys.executable, "-c", _OPEN_CACHE, str(seen), str(source), str(repo)]],
        LocalPolicy(repo),
        stop_on_failure=True,
    )

    assert not result.passed
    assert "must not use a worktree cache" in result.artifact
    assert seen.read_text() == ""


def test_a_local_run_without_an_evidence_context_has_no_stage_evidence(
    tmp_path: Path,
) -> None:
    result = run_gate([_py("print(1)")], LocalPolicy(tmp_path), stop_on_failure=True)

    assert result.evidence is None


def test_the_qa_stages_evidence_lists_every_command_and_not_run_for_the_gate_after_a_failed_preparation(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)

    result = run_qa_stages(
        [_py("import sys; sys.exit(2)"), _py("print('never')")],
        [_py("print('gate')")],
        CleanRoomPolicy(repo, head),
        environment_probes=[_py("print('probe')")],
    )

    assert result.evidence is not None
    assert [(s.stage_id, s.result) for s in result.evidence.document.stages] == [
        ("preparation-1", "fail"),
        ("preparation-2", "not_run"),
        ("environment-probe-1", "pass"),
        ("gate-1", "not_run"),
    ]


def test_the_qa_stages_evidence_of_a_passing_run_covers_preparation_and_gate(
    tmp_path: Path,
) -> None:
    repo, head = _committed_repo(tmp_path)

    result = run_qa_stages(
        [_py("print('prep')")],
        [_py("print('a')"), _py("import sys; sys.exit(1)"), _py("print('c')")],
        CleanRoomPolicy(repo, head),
    )

    assert result.evidence is not None
    assert [(s.stage_id, s.result) for s in result.evidence.document.stages] == [
        ("preparation-1", "pass"),
        ("gate-1", "pass"),
        ("gate-2", "fail"),
        ("gate-3", "not_run"),
    ]


def test_the_log_trailer_links_to_the_evidence_document() -> None:
    digest = "ab" * 32
    trailer = format_evidence_trailer(
        f"qa-artifacts/{digest}.stage-evidence.json", digest
    )

    assert trailer.endswith("\n")
    assert parse_evidence_trailer(
        ["$ x", "exit_code=0", "out", trailer.rstrip("\n")]
    ) == (
        f"qa-artifacts/{digest}.stage-evidence.json",
        digest,
    )
    assert parse_evidence_trailer(["$ x", "exit_code=0"]) is None


class _GroupPolicy:
    """An execution policy that carries its own executor of command groups: the seam a runtime
    executor plugs into, recording what the gate runner handed it."""

    def __init__(
        self,
        root: Path,
        results: dict[str, list[int]],
        *,
        cold: bool = False,
        default_evidence: EvidenceContext | None = None,
    ) -> None:
        self.root = root
        self.results = results
        self.groups: list[CommandGroup] = []
        self.seen_cold: bool | None = None
        self._cold = cold
        self._default_evidence = default_evidence

    @property
    def is_cold(self) -> bool:
        return self._cold

    @contextmanager
    def checkout(self) -> Iterator[Path]:
        yield self.root

    def default_evidence_context(self) -> EvidenceContext | None:
        return self._default_evidence

    def executor(self) -> _GroupPolicy:
        return self

    def run_groups(
        self, groups: Sequence[CommandGroup], checkout: Path, run: GroupContext
    ) -> list[GroupRun]:
        self.groups = list(groups)
        self.seen_cold = run.cold
        runs: list[GroupRun] = []
        for group in groups:
            codes = self.results.get(group.group)
            if codes is None:
                runs.append(
                    GroupRun(
                        group,
                        [],
                        [approved_command_text(c) for c in group.commands],
                        [],
                        True,
                    )
                )
                continue
            ran = [
                StageCommand(
                    command=approved_command_text(command),
                    executed=approved_command_text(command),
                    exit_code=code,
                    output="",
                )
                for command, code in zip(group.commands, codes, strict=False)
            ]
            unreached = [approved_command_text(c) for c in group.commands[len(ran) :]]
            checks = [
                {
                    "command": item.command,
                    "result": "pass" if item.exit_code == 0 else "fail",
                    "evidence": "",
                }
                for item in ran
            ]
            runs.append(GroupRun(group, ran, unreached, checks, False))
        return runs


def test_run_qa_stages_hands_its_command_groups_to_the_policy_executor(
    tmp_path: Path,
) -> None:
    policy = _GroupPolicy(tmp_path, {"preparation": [0], "gate": [0, 1]})

    result = run_qa_stages(
        ["make bootstrap"],
        ["make lint", "make test", "make docs"],
        policy,
        environment_probes=["probe"],
        project_file_checks=["uv lock --check"],
        evidence=EvidenceContext("a" * 40),
    )

    shown = [
        (group.group, group.run_when, group.stop_on_failure, list(group.commands))
        for group in policy.groups
    ]
    assert shown == [
        ("preparation", "always", True, ["make bootstrap"]),
        ("environment-probe", "after-failure", False, ["probe"]),
        ("project-file-check", "after-failure", False, ["uv lock --check"]),
        ("gate", "after-success", True, ["make lint", "make test", "make docs"]),
    ]
    assert result.failed_stage == "gate"
    assert [check["result"] for check in result.gate_checks] == ["pass", "fail"]
    assert result.evidence is not None
    results = [
        (stage.stage_id, stage.result) for stage in result.evidence.document.stages
    ]
    assert results == [
        ("preparation-1", "pass"),
        ("gate-1", "pass"),
        ("gate-2", "fail"),
        ("gate-3", "not_run"),
    ]


def test_run_gate_hands_one_gate_group_to_the_policy_executor(tmp_path: Path) -> None:
    policy = _GroupPolicy(tmp_path, {"gate": [1]})

    result = run_gate(["make lint", "make test"], policy, stop_on_failure=True)

    assert [(g.group, g.run_when, g.stop_on_failure) for g in policy.groups] == [
        ("gate", "always", True)
    ]
    assert [check["result"] for check in result.checks] == ["fail"]


def test_concise_evidence_extracts_cargo_and_pytest_failure_details() -> None:
    from harness.gate_runner.gate_runner import concise_evidence

    cargo_output = (
        "running 5 tests\n"
        "test starts_cleanly ... ok\n"
        "test stop_restart_with_long_tmpdir ... FAILED\n"
        "test second_failure ... FAILED\n"
        "failures:\n"
        "thread 'stop_restart_with_long_tmpdir' panicked at crates/harness-runtime/tests/stop_restart.rs:74:33:\n"
        "assertion failed: no readiness line\n"
        "test result: FAILED. 3 passed; 2 failed\n"
    )
    cargo_ev = concise_evidence(cargo_output, failed=True)
    assert "stop_restart_with_long_tmpdir" in cargo_ev
    assert "second_failure" in cargo_ev
    assert "panicked at" in cargo_ev
    assert not cargo_ev.startswith("running 5 tests")

    pytest_output = (
        "collecting ... collected 3 items\n"
        "tests/core/test_x.py::test_a PASSED\n"
        "FAILED tests/core/test_x.py::test_b - AssertionError: expected 1 == 2\n"
        "AssertionError: expected 1 == 2\n"
    )
    pytest_ev = concise_evidence(pytest_output, failed=True)
    assert "tests/core/test_x.py::test_b" in pytest_ev
    assert "AssertionError" in pytest_ev

    # Passing checks keep first-line concise behavior.
    assert concise_evidence(cargo_output, failed=False) == "running 5 tests"


def test_execution_policy_is_cold_and_default_evidence_are_polymorphic(
    tmp_path: Path,
) -> None:
    evidence = EvidenceContext("b" * 40)
    policy = _GroupPolicy(
        tmp_path,
        {"gate": [0]},
        cold=True,
        default_evidence=evidence,
    )

    result = run_gate(["make lint"], policy, stop_on_failure=True)

    assert policy.seen_cold is True
    assert result.evidence is not None
    assert result.evidence.document.stages[0].candidate_sha == "b" * 40


def test_run_gate_times_out_hanging_command_with_partial_result(tmp_path: Path) -> None:
    policy = LocalPolicy(tmp_path, command_timeout_seconds=2.0)
    hanging = _py("import sys, time; print('before-hang', flush=True); time.sleep(10)")

    with pytest.raises(GateRunnerError, match="timed out") as caught:
        run_gate([_py("print('first-ok')"), hanging], policy, stop_on_failure=True)

    partial = caught.value.partial_result
    assert partial is not None
    assert len(partial.checks) == 2
    assert partial.checks[0]["result"] == "pass"
    assert partial.checks[1]["result"] == "fail"
    assert "timed out" in partial.checks[1]["evidence"]


def test_run_git_forces_c_locale_for_consistent_diagnostics(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from harness.gate_runner.gate_runner import _run_git

    captured_env: dict[str, str] = {}

    def fake_run(
        command: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        env = kwargs.get("env")
        if isinstance(env, dict):
            captured_env.update(env)
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr("harness.gate_runner.gate_runner.subprocess.run", fake_run)
    _run_git(["git", "--version"])

    assert captured_env.get("LC_ALL") == "C"
