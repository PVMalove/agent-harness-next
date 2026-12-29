"""Тесты запуска теста на мутанте (`run_test(mutant_ref=…)`, issue #1638).

Ветки ответа проверяются через подменный launcher, а убийство настоящего мутанта — в реальной
песочнице; без неё на хосте эти тесты пропускаются.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from harness.health import isolated_runner as runner
from harness.health import isolated_runner_mutant as mutants
from harness.orchestration.mutation import plan_mutants
from harness.orchestration.mutation.model import CATEGORIES
from harness.orchestration.mutation.python_ast import PythonAstAdapter
from harness.storage import storage_path
from tests.health.test_isolated_runner import _sandbox_detail

ROOT = Path(__file__).resolve().parents[2]
SOURCE = """\
def allowed(age):
    if age >= 18:
        return True
    return False


def twice(a, b):
    first = 1 if a > 0 else 0
    second = 1 if a > 0 else 0
    return first + second + b
"""
TESTS = """\
import unittest
from pathlib import Path

from src.calc import allowed


class Age(unittest.TestCase):
    def test_boundary(self):
        self.assertTrue(allowed(18))

    def test_weak(self):
        self.assertTrue(allowed(30))

    def test_broken(self):
        self.assertTrue(allowed(3))

    def test_writes(self):
        Path("tests/written.txt").write_text("x")
        self.assertTrue(allowed(18))
"""
FINGERPRINT = "0" * 64
STARTED = runner.Launch(started=True, exit_code=0)


def _git(repo: Path, *arguments: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=T", "-c", "user.email=t@example.com", *arguments],
        cwd=repo, capture_output=True, text=True, check=True,
    )
    return done.stdout


@pytest.fixture
def project() -> Iterator[Path]:
    """A committed Git project with src/, unittest tests and the runner settings."""
    base = storage_path(ROOT, "runs", "tests")
    base.mkdir(parents=True, exist_ok=True)
    repo = Path(tempfile.mkdtemp(prefix="imut-", dir=base)).resolve()
    for name, text in (
        ("src/__init__.py", ""),
        ("src/calc.py", SOURCE),
        ("src/Calc.cs", "class Calc {}\n"),
        ("tests/__init__.py", ""),
        ("tests/test_calc.py", TESTS),
        (".gitignore", ".harness/.sandboxes/\n"),
        (
            ".harness/project.json",
            json.dumps(
                {
                    "test_paths": ["tests/**"],
                    "test_runner": {
                        "command": [sys.executable, "-m", "unittest", "{test_id}"]
                    },
                }
            ),
        ),
    ):
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")
    _git(repo, "init", "-q", "--template=")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "init")
    yield repo
    shutil.rmtree(repo, ignore_errors=True)


def _ref(repo: Path, operator: str, path: str = "src/calc.py") -> str:
    """The reference of the first mutant with this operator, as the mutation report names it."""
    found = PythonAstAdapter().discover(repo, [path])
    candidate = min(
        (item for item in found if item.operator_id == operator),
        key=lambda item: item.stable_key,
    )
    reference = mutants.finding_ref(path, candidate.fingerprint)
    assert reference is not None
    return reference


@dataclass
class FakeLauncher:
    """Answers each selected test in turn; a probe always succeeds."""

    tests: list[runner.Launch]
    argv: list[list[str]] = field(default_factory=list)
    probes: list[list[str]] = field(default_factory=list)
    envs: list[Mapping[str, str]] = field(default_factory=list)
    timeouts: list[float] = field(default_factory=list)
    mutated: list[str] = field(default_factory=list)

    def __call__(
        self,
        build: Callable[[int], list[str]],
        *,
        env: Mapping[str, str],
        log: Path,
        timeout: float,
        session: bool = False,
    ) -> runner.Launch:
        argv = build(7)
        if runner.PROBE_SCRIPT in argv:
            Path(argv[-1]).write_text("ok", encoding="utf-8")
            self.probes.append(argv)
            return STARTED
        self.argv.append(argv)
        self.envs.append(env)
        self.timeouts.append(timeout)
        source, target = _mounts(argv)[-1][1:]
        if target.endswith("calc.py"):
            self.mutated.append(Path(source).read_text(encoding="utf-8"))
        return self.tests[len(self.argv) - 1]


def _mounts(argv: list[str]) -> list[tuple[str, str, str]]:
    return [
        (part, argv[index + 1], argv[index + 2])
        for index, part in enumerate(argv)
        if part in ("--bind", "--ro-bind")
    ]


def _run(
    repo: Path,
    launcher: FakeLauncher,
    mutant_ref: str,
    *,
    test_id: str = "tests.test_calc.Age.test_boundary",
    readonly_tests: bool = False,
    platform: str = "linux",
) -> runner.Outcome:
    return runner.run_test(
        repo,
        test_id,
        mutant_ref=mutant_ref,
        readonly_tests=readonly_tests,
        launcher=launcher,
        platform=platform,
        which=lambda name: "/usr/bin/bwrap",
        environ={"PATH": "/usr/bin"},
    )


# --- the reference --------------------------------------------------------------------------


def test_finding_ref_joins_the_report_fields_verbatim() -> None:
    assert (
        mutants.finding_ref("src/calc.py", FINGERPRINT) == f"src/calc.py:{FINGERPRINT}"
    )


@pytest.mark.parametrize(
    "path",
    ["a b.py", "src/ключ.py", "src/a(1).py", "../a.py", "src/../a.py", "src//a.py",
     "src/./a.py", "/abs.py", ".harness/a.py", "src/", "", "a" * 256],
)
def test_a_path_outside_the_format_has_no_reference(path: str) -> None:
    assert mutants.finding_ref(path, FINGERPRINT) is None


@pytest.mark.parametrize(
    "reference",
    ["", FINGERPRINT, "src/calc.py", "src/calc.py:abc", f"src/../calc.py:{FINGERPRINT}",
     f".harness/health/a.py:{FINGERPRINT}", f"src/calc.py:{'A' * 64}",
     f"src/calc.py:{FINGERPRINT}\n", f"-src/calc.py:{FINGERPRINT}",
     f"$(id).py:{FINGERPRINT}", f"tests/test_calc.py:{FINGERPRINT}"],
)
def test_an_invalid_reference_is_refused_without_a_launch(
    project: Path, reference: str
) -> None:
    launcher = FakeLauncher([])
    outcome = _run(project, launcher, reference)
    assert (outcome.result, outcome.reason, outcome.status) == (
        "refused", "mutant_ref_invalid", runner.EXIT_REFUSED,
    )
    assert launcher.argv == launcher.probes == []


@pytest.mark.parametrize("path", ["src/Calc.cs", "src/calc.ts", "src/calc"])
def test_another_language_is_refused_on_every_host(project: Path, path: str) -> None:
    launcher = FakeLauncher([])
    outcome = _run(project, launcher, f"{path}:{FINGERPRINT}", platform="win32")
    assert (outcome.result, outcome.reason) == ("refused", "language_not_supported")
    assert launcher.argv == launcher.probes == []


def test_the_test_id_is_checked_before_the_reference(project: Path) -> None:
    outcome = _run(project, FakeLauncher([]), "bad", test_id="a;b")
    assert (outcome.test_id, outcome.reason) == (None, "test_id_invalid")


@pytest.mark.parametrize("path", ["src/calc.py", "src/missing.py", "missing/calc.py"])
def test_an_unknown_mutant_is_refused(project: Path, path: str) -> None:
    launcher = FakeLauncher([])
    outcome = _run(project, launcher, f"{path}:{FINGERPRINT}")
    assert (outcome.result, outcome.reason) == ("refused", "mutant_not_found")
    assert launcher.argv == launcher.probes == []


def test_a_symlinked_source_is_refused(project: Path) -> None:
    reference = _ref(project, "gte-to-gt")
    (project / "alias").symlink_to(project / "src", target_is_directory=True)
    (project / "src" / "link.py").symlink_to(project / "src" / "calc.py")
    fingerprint = reference.rpartition(":")[2]
    for path in ("alias/calc.py", "src/link.py"):
        outcome = _run(project, FakeLauncher([]), f"{path}:{fingerprint}")
        assert outcome.reason == "mutant_ref_invalid"


def test_a_project_without_the_mutation_core_refuses(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reference = _ref(project, "gte-to-gt")
    monkeypatch.setitem(sys.modules, "harness.orchestration.mutation.registry", None)
    outcome = _run(project, FakeLauncher([]), reference)
    assert (outcome.result, outcome.reason) == ("refused", "mutation_unavailable")


def test_a_mutant_that_does_not_compile_is_refused(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from harness.orchestration.mutation import python_ast

    reference = _ref(project, "gte-to-gt")
    monkeypatch.setattr(python_ast, "apply_mutant", lambda source, mutant: b"def (")
    assert _run(project, FakeLauncher([]), reference).reason == "mutant_not_found"


def test_a_repeated_expression_selects_the_sampled_mutant(project: Path) -> None:
    found = PythonAstAdapter().discover(project, ["src/calc.py"])
    twins = [item for item in found if item.symbol == "twice" and item.operator_id == "gt-to-gte"]
    assert len(twins) == 2 and len({item.fingerprint for item in twins}) == 1
    sampled = next(
        item
        for item in plan_mutants(found, CATEGORIES, 100).selected
        if item.fingerprint == twins[0].fingerprint
    )
    launcher = FakeLauncher([STARTED, runner.Launch(True, 1)])
    _run(project, launcher, _ref(project, "gt-to-gte"))
    changed = [
        number
        for number, (old, new) in enumerate(
            zip(SOURCE.splitlines(), launcher.mutated[0].splitlines(), strict=True), 1
        )
        if old != new
    ]
    assert changed == [sampled.line]


# --- the answers ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("launches", "result", "reason", "exit_code", "status"),
    [
        ([STARTED, runner.Launch(True, 1)], "killed_mutant", "red_on_mutant", 1, 0),
        ([STARTED, STARTED], "mutant_survived", "green_on_mutant", 0, 1),
        ([runner.Launch(True, 1)], "candidate_failed", "test_failed", 1, 1),
        ([runner.Launch(True, None, True)], "candidate_failed", "timeout", None, 1),
        ([STARTED, runner.Launch(True, None, True)], "mutant_timeout", "timeout", None, 1),
        ([STARTED, runner.Launch(True, 2)], "mutant_error", "test_failed", 2, 1),
        ([runner.Launch(False, 1)], "refused", "isolation_unavailable", None, 3),
        ([STARTED, runner.Launch(False, 1)], "refused", "isolation_unavailable", None, 3),
    ],
)
def test_the_answer_combines_both_runs(
    project: Path,
    launches: list[runner.Launch],
    result: str,
    reason: str,
    exit_code: int | None,
    status: int,
) -> None:
    launcher = FakeLauncher(launches)
    outcome = _run(project, launcher, _ref(project, "gte-to-gt"))
    assert (outcome.result, outcome.reason, outcome.exit_code, outcome.status) == (
        result, reason, exit_code, status,
    )
    assert len(launcher.argv) == len(launches)
    assert outcome.run_id is not None
    # The run id names the log of the last executed run.
    assert outcome.run_id in launcher.envs[-1]["XDG_CACHE_HOME"]
    assert "calc.py" not in runner.render(outcome)


def test_the_mutant_is_the_last_read_only_mount_of_its_own_run(project: Path) -> None:
    launcher = FakeLauncher([STARTED, STARTED])
    _run(project, launcher, _ref(project, "gte-to-gt"))
    target = str(project / "src" / "calc.py")
    candidate, mutant = map(_mounts, launcher.argv)
    assert target not in [item[2] for item in candidate]
    flag, source, mounted = mutant[-1]
    assert (flag, mounted) == ("--ro-bind", target)
    # The probe of the mutant run sees the same mount, and the copy does not outlive the run.
    assert _mounts(launcher.probes[-1])[-1] == mutant[-1]
    assert not Path(source).exists()
    assert "if age > 18:" in launcher.mutated[0]
    assert (project / "src" / "calc.py").read_text(encoding="utf-8") == SOURCE
    # A shared bytecode cache could serve the candidate's bytecode to the mutant.
    first, second = (env["PYTHONPYCACHEPREFIX"] for env in launcher.envs)
    assert first != second


def test_a_writable_test_zone_is_a_private_copy(project: Path) -> None:
    launcher = FakeLauncher([STARTED, STARTED])
    _run(project, launcher, _ref(project, "gte-to-gt"))
    zone = str(project / "tests")
    for argv in launcher.argv:
        (source,) = [source for flag, source, target in _mounts(argv) if target == zone]
        assert source != zone and not Path(source).exists()


def test_a_zone_copy_keeps_symlinks_as_links(project: Path) -> None:
    zone = project / "tests"
    (zone / "data").mkdir()
    (zone / "data" / "source").symlink_to("../../src", target_is_directory=True)
    (zone / "gone").symlink_to("missing")
    copy = project / "copy"
    runner._copy_zone(zone, copy)
    assert os.readlink(copy / "data" / "source") == "../../src"
    assert os.readlink(copy / "gone") == "missing"
    assert (copy / "test_calc.py").read_text(encoding="utf-8") == TESTS


def test_read_only_tests_need_no_copy(project: Path) -> None:
    launcher = FakeLauncher([STARTED, STARTED])
    _run(project, launcher, _ref(project, "gte-to-gt"), readonly_tests=True)
    targets = [item[2] for argv in launcher.argv for item in _mounts(argv)]
    assert str(project / "tests") not in targets


def test_the_mutant_timeout_follows_the_candidate(project: Path) -> None:
    launcher = FakeLauncher([STARTED, STARTED])
    _run(project, launcher, _ref(project, "gte-to-gt"))
    assert launcher.timeouts == [runner.TIMEOUT_SECONDS, 30.0]
    assert mutants.mutant_timeout(20.0) == 60.0
    assert mutants.mutant_timeout(200.0) == runner.TIMEOUT_SECONDS


# --- the entry point ------------------------------------------------------------------------


def test_main_accepts_only_the_flag_after_the_test_id(
    project: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    reference = f"src/Calc.cs:{FINGERPRINT}"
    for arguments in (
        ["t", "--mutant-ref", reference],
        ["--mutant-ref", reference, "t"],
        ["t", "--mutant-ref"],
        ["t", f"--mutant-ref={reference}"],
        ["t", "--mutant-ref", reference, "x"],
    ):
        assert runner.main([str(project), *arguments]) == runner.EXIT_REFUSED
    answers = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [item["reason"] for item in answers] == [
        "language_not_supported", *["test_id_invalid"] * 4
    ]
    assert list(answers[0]) == [
        "test_id", "result", "reason", "detail", "exit_code", "run_id",
    ]


# --- a real test process without a sandbox ---------------------------------------------------


def _replay(repo: Path) -> runner.Launcher:
    """Run the command in a copy of the project where the read-only mounts are plain files."""

    def launcher(
        build: Callable[[int], list[str]],
        *,
        env: Mapping[str, str],
        log: Path,
        timeout: float,
        session: bool = False,
    ) -> runner.Launch:
        argv = build(7)
        if runner.PROBE_SCRIPT in argv:
            Path(argv[-1]).write_text("ok", encoding="utf-8")
            return STARTED
        with tempfile.TemporaryDirectory() as directory:
            copy = Path(directory) / "copy"
            shutil.copytree(
                repo, copy, ignore=shutil.ignore_patterns(".sandboxes", ".git")
            )
            for flag, source, target in _mounts(argv):
                if flag == "--ro-bind" and target.startswith(str(repo)):
                    shutil.copyfile(source, copy / Path(target).relative_to(repo))
            done = subprocess.run(
                argv[argv.index("--") + 1 :],
                cwd=copy, env={**os.environ, "PYTHONPYCACHEPREFIX": env["PYTHONPYCACHEPREFIX"]},
                capture_output=True, timeout=timeout, check=False,
            )
        return runner.Launch(True, done.returncode)

    return launcher


VERDICTS = pytest.mark.parametrize(
    ("test", "result"),
    [
        ("test_boundary", "killed_mutant"),
        ("test_weak", "mutant_survived"),
        ("test_broken", "candidate_failed"),
        ("test_writes", "killed_mutant"),
    ],
)


@VERDICTS
def test_a_real_test_run_decides_the_answer(project: Path, test: str, result: str) -> None:
    outcome = runner.run_test(
        project,
        f"tests.test_calc.Age.{test}",
        mutant_ref=_ref(project, "gte-to-gt"),
        launcher=_replay(project),
        platform="linux",
        which=lambda name: "/usr/bin/bwrap",
    )
    assert outcome.result == result, outcome
    assert _git(project, "status", "--porcelain") == ""


# --- the real sandbox -----------------------------------------------------------------------


@pytest.fixture
def sandboxed(project: Path) -> Path:
    detail = _sandbox_detail()
    if detail is not None:
        pytest.skip(f"isolation unavailable on this host: {detail}")
    return project


@VERDICTS
def test_sandbox_checks_the_test_on_both_versions(
    sandboxed: Path, test: str, result: str
) -> None:
    head = _git(sandboxed, "rev-parse", "HEAD")
    outcome = runner.run_test(
        sandboxed,
        f"tests.test_calc.Age.{test}",
        mutant_ref=_ref(sandboxed, "gte-to-gt"),
    )
    assert outcome.result == result, outcome
    assert _git(sandboxed, "status", "--porcelain") == ""
    assert _git(sandboxed, "rev-parse", "HEAD") == head
    assert not (sandboxed / "tests" / "written.txt").exists()


def _install_runner(repo: Path) -> None:
    """The installed layout `run-test.sh` loads, with the mutation core."""
    installed = repo / ".harness"
    ignore = shutil.ignore_patterns("__pycache__", ".claude", "frontend")
    for name in ("health", "repo_map", "fmea", "orchestration/mutation"):
        shutil.copytree(ROOT / "harness" / name, installed / name, ignore=ignore)
    for name in (
        "orchestration/__init__.py", "errors.py", "storage.py", "json_types.py",
        "configuration.py",
    ):
        shutil.copyfile(ROOT / "harness" / name, installed / name)
    hook = repo / ".claude" / "hooks" / "run-test.sh"
    hook.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / "harness/project/hooks/run-test.sh", hook)


def _shim(repo: Path, *arguments: str) -> tuple[int, dict[str, object]]:
    done = subprocess.run(
        ["bash", str(repo / ".claude/hooks/run-test.sh"), *arguments],
        capture_output=True, text=True, timeout=120, check=False,
        env={"PATH": os.environ["PATH"]},
    )
    assert done.stderr == "" and len(done.stdout.splitlines()) == 1
    answer = json.loads(done.stdout)
    assert isinstance(answer, dict)
    return done.returncode, answer


@pytest.mark.skipif(sys.platform == "win32", reason="the shim is checked on POSIX bash")
def test_shim_finds_the_mutant_with_the_installed_core(project: Path) -> None:
    _install_runner(project)
    code, answer = _shim(
        project, "t.a", "--mutant-ref", f"src/calc.py:{FINGERPRINT}"
    )
    assert (code, answer["reason"]) == (3, "mutant_not_found")
    shutil.rmtree(project / ".harness" / "orchestration")
    code, answer = _shim(
        project, "t.a", "--mutant-ref", f"src/calc.py:{FINGERPRINT}"
    )
    assert (code, answer["reason"]) == (3, "mutation_unavailable")


def test_sandbox_kills_a_mutant_through_the_shim(sandboxed: Path) -> None:
    _install_runner(sandboxed)
    code, answer = _shim(
        sandboxed,
        "tests.test_calc.Age.test_boundary",
        "--mutant-ref",
        _ref(sandboxed, "gte-to-gt"),
    )
    assert (code, answer["result"], answer["reason"]) == (
        0, "killed_mutant", "red_on_mutant",
    )
