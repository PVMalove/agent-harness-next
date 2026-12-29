"""The Codex, Gemini and Antigravity launchers with `--mutant-ref` and the diff-guard (#1638)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from harness.health import (
    antigravity_test_author,
    codex_test_author,
    gemini_test_author,
    isolated_runner,
    test_author,
)

RUNTIMES = ("codex", "gemini", "antigravity")
PLAIN_INTRO = "Write one behavioral test using only the context below. Return "
TEST_FILE = "tests/test_age.py"
NODE = f"{TEST_FILE}::test_age"
BEFORE = "from src.age import adult\n\n\ndef test_age():\n    assert adult(30)\n"
AFTER = BEFORE + "    assert adult(18)\n"
FINGERPRINT = "0" * 64


class Launched:
    """The model CLI calls and the runner calls of one launch."""

    def __init__(self) -> None:
        self.prompts: list[str] = []
        self.tests: list[tuple[str, dict[str, object]]] = []
        self.after = AFTER
        self.outcome = isolated_runner.Outcome(
            NODE, "killed_mutant", "red_on_mutant", exit_code=1, run_id="f" * 16
        )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = (tmp_path / "repo").resolve()
    for name, text in (
        ("src/age.py", "def adult(age):\n    return age >= 18\n"),
        ("src/Age.cs", "class Age {}\n"),
        (TEST_FILE, BEFORE),
        ("prompt.txt", "One requirement"),
    ):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8", newline="\n")
    subprocess.run(["git", "init", "-q", "--template=", str(root)], check=True)
    return root


def _configure(repo: Path, runtime: str, **extra: object) -> None:
    (repo / ".harness").mkdir(exist_ok=True)
    (repo / ".harness" / "project.json").write_text(
        json.dumps(
            {
                "test_paths": ["tests/**"],
                "test_runner": {"command": ["python3", "-m", "pytest", "{test_id}"]},
                "test_author": {"runtime": runtime, "model": "m", "effort": "medium"},
                **extra,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def launched(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Launched:
    """Fake model CLIs that record their prompt and answer with one proposal."""
    record = Launched()
    seen = tmp_path / "prompt-seen.txt"
    real_run = subprocess.run

    def proposal() -> str:
        return json.dumps(
            {"path": TEST_FILE, "before": BEFORE, "after": record.after, "test_id": NODE}
        )

    def command(response: Path | None) -> list[str]:
        script = (
            "import pathlib, sys\n"
            "pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())\n"
            "out = sys.argv[3]\n"
            "pathlib.Path(out).write_text(sys.argv[2]) if out else print(sys.argv[2])\n"
        )
        return [sys.executable, "-c", script, str(seen), proposal(), str(response or "")]

    def run_test(
        checkout: Path, test_id: str, **options: object
    ) -> isolated_runner.Outcome:
        record.tests.append((test_id, options))
        return record.outcome

    def tracked(argv: list[str], **options: object) -> object:
        done = real_run(argv, **options)  # type: ignore[call-overload]
        if argv[0] == sys.executable:
            record.prompts.append(seen.read_text(encoding="utf-8"))
        return done

    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(isolated_runner, "probe", lambda *_a, **_k: None)
    monkeypatch.setattr(isolated_runner, "run_test", run_test)
    monkeypatch.setattr(
        codex_test_author, "_command", lambda b, s, schema, response: command(response)
    )
    monkeypatch.setattr(gemini_test_author, "_command", lambda *_a: command(None))
    monkeypatch.setattr(antigravity_test_author, "_command", lambda *_a: command(None))
    monkeypatch.setattr(subprocess, "run", tracked)
    return record


def _launch(repo: Path, *extra: str) -> int:
    return test_author.main(
        ["run", "--repo", str(repo), "--prompt-file", str(repo / "prompt.txt"), *extra]
    )


def _reference(repo: Path) -> str:
    from harness.health.isolated_runner_mutant import finding_ref
    from harness.orchestration.mutation.python_ast import PythonAstAdapter

    (mutant, *_) = (
        item
        for item in PythonAstAdapter().discover(repo, ["src/age.py"])
        if item.operator_id == "gte-to-gt"
    )
    reference = finding_ref("src/age.py", mutant.fingerprint)
    assert reference is not None
    return reference


@pytest.mark.parametrize("runtime", RUNTIMES)
@pytest.mark.parametrize(
    ("result", "reason"),
    [
        ("killed_mutant", "red_on_mutant"),
        ("mutant_survived", "green_on_mutant"),
        ("candidate_failed", "test_failed"),
    ],
)
def test_the_reference_reaches_the_runner_and_its_answer_returns(
    repo: Path,
    launched: Launched,
    capsys: pytest.CaptureFixture[str],
    runtime: str,
    result: str,
    reason: str,
) -> None:
    _configure(repo, runtime)
    reference = _reference(repo)
    launched.outcome = isolated_runner.Outcome(
        NODE, result, reason, exit_code=1, run_id="f" * 16
    )
    assert _launch(repo, "--mutant-ref", reference) == 0
    assert launched.tests == [
        (NODE, {"mutant_ref": reference, "readonly_tests": True})
    ]
    answer = json.loads(capsys.readouterr().out)
    assert (answer["result"], answer["reason"]) == (result, reason)
    (prompt,) = launched.prompts
    assert "Strengthen one existing test or add one new test" in prompt
    assert "keep every existing test, assertion and parameter case" in prompt
    assert prompt.endswith("\n\nOne requirement")


@pytest.mark.parametrize("runtime", RUNTIMES)
@pytest.mark.parametrize(
    ("reference", "reason"),
    [
        (f"src/Age.ts:{FINGERPRINT}", "language_not_supported"),
        ("src/age.py", "mutant_ref_invalid"),
        (f"src/age.py:{FINGERPRINT}", "mutant_not_found"),
    ],
)
def test_a_refused_reference_never_starts_the_model(
    repo: Path,
    launched: Launched,
    capsys: pytest.CaptureFixture[str],
    runtime: str,
    reference: str,
    reason: str,
) -> None:
    _configure(repo, runtime)
    assert _launch(repo, "--mutant-ref", reference) == 3
    answer = json.loads(capsys.readouterr().out)
    assert (answer["result"], answer["reason"]) == ("refused", reason)
    assert launched.prompts == [] and launched.tests == []
    assert (repo / TEST_FILE).read_text(encoding="utf-8") == BEFORE


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_launch_without_a_reference_is_unchanged(
    repo: Path, launched: Launched, runtime: str
) -> None:
    _configure(repo, runtime)
    assert _launch(repo) == 0
    assert launched.tests == [(NODE, {"readonly_tests": True})]
    (prompt,) = launched.prompts
    assert prompt.startswith(PLAIN_INTRO)
    assert prompt.endswith("Use a final newline in the updated text.\n\nOne requirement")


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_csharp_weakening_proposal_is_refused(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    runtime: str,
) -> None:
    cs_path = "tests/AgeTests.cs"
    cs_before = (
        "using Xunit;\n"
        "public class AgeTests {\n"
        "    [Theory]\n"
        "    [InlineData(18)]\n"
        "    [InlineData(21)]\n"
        "    public void Adult(int age) { Assert.True(age >= 18); }\n"
        "}\n"
    )
    cs_after = cs_before.replace("    [InlineData(21)]\n", "")
    (repo / cs_path).write_text(cs_before, encoding="utf-8", newline="\n")
    _configure(repo, runtime)
    proposal = json.dumps(
        {"path": cs_path, "before": cs_before, "after": cs_after, "test_id": f"{cs_path}::Adult"}
    )
    seen = repo / "prompt-seen.txt"
    script = (
        "import pathlib, sys\n"
        "pathlib.Path(sys.argv[1]).write_bytes(sys.stdin.buffer.read())\n"
        "out = sys.argv[3]\n"
        "pathlib.Path(out).write_text(sys.argv[2]) if out else print(sys.argv[2])\n"
    )

    def command(response: Path | None) -> list[str]:
        return [sys.executable, "-c", script, str(seen), proposal, str(response or "")]

    ran: list[str] = []

    def fake_run(_c: Path, tid: str, **_k: object) -> isolated_runner.Outcome:
        ran.append(tid)
        return isolated_runner.Outcome(tid, "passed", "test_passed", exit_code=0, run_id="f" * 16)

    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(isolated_runner, "probe", lambda *_a, **_k: None)
    monkeypatch.setattr(isolated_runner, "run_test", fake_run)
    monkeypatch.setattr(
        codex_test_author, "_command", lambda b, s, schema, response: command(response)
    )
    monkeypatch.setattr(gemini_test_author, "_command", lambda *_a: command(None))
    monkeypatch.setattr(antigravity_test_author, "_command", lambda *_a: command(None))

    assert _launch(repo) == 3
    assert json.loads(capsys.readouterr().out) == {
        "status": "disabled",
        "reason": "test_weakened",
    }
    assert ran == []
    assert (repo / cs_path).read_text(encoding="utf-8") == cs_before


@pytest.mark.parametrize("runtime", RUNTIMES)
def test_a_weakening_proposal_is_refused(
    repo: Path, launched: Launched, capsys: pytest.CaptureFixture[str], runtime: str
) -> None:
    _configure(repo, runtime)
    launched.after = BEFORE.replace("    assert adult(30)\n", "    adult(30)\n")
    assert _launch(repo) == 3
    assert json.loads(capsys.readouterr().out) == {
        "status": "disabled",
        "reason": "test_weakened",
    }
    assert launched.tests == []
    assert (repo / TEST_FILE).read_text(encoding="utf-8") == BEFORE
    _configure(
        repo,
        runtime,
        quality_metrics={"mutation": {"hardening": {"diff_guard": False}}},
    )
    assert _launch(repo) == 0


@pytest.mark.parametrize(
    ("runtime", "main"),
    [("gemini", gemini_test_author.main), ("antigravity", antigravity_test_author.main)],
)
def test_the_adapter_command_line_takes_the_reference(
    repo: Path,
    launched: Launched,
    runtime: str,
    main: Callable[[list[str]], int],
) -> None:
    _configure(repo, runtime)
    reference = _reference(repo)
    arguments = ["run", "--repo", str(repo), "--prompt-file", str(repo / "prompt.txt")]
    assert main([*arguments, "--mutant-ref", reference]) == 0
    assert launched.tests[0][1]["mutant_ref"] == reference


@pytest.mark.parametrize("with_reference", [True, False])
def test_the_claude_author_receives_the_reference_in_its_prompt(
    repo: Path, monkeypatch: pytest.MonkeyPatch, with_reference: bool
) -> None:
    prompts: list[object] = []

    def execute(argv: list[str], **options: object) -> subprocess.CompletedProcess[str]:
        prompts.append(options["input"])
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(shutil, "which", lambda name: name)
    monkeypatch.setattr(test_author, "preflight_author", lambda *_a, **_k: None)
    monkeypatch.setattr(test_author, "execute", execute)
    _configure(repo, "claude")
    reference = f"src/age.py:{FINGERPRINT}"
    extra = ["--mutant-ref", reference] if with_reference else []
    assert _launch(repo, *extra) == 0
    expected = f"One requirement\n\nfinding_ref: {reference}\n"
    assert prompts == [expected if with_reference else "One requirement"]
