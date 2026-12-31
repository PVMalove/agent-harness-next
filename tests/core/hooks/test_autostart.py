"""Правило `runtime-autostart` (ADR 0031, раздел 5) с поддельным бинарником `harness-runtime`.

Бинарник записывает свои аргументы и окружение и отвечает заданной строкой JSON и кодом.
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from harness.project.hooks import guard

from .support import ISSUE, RUNTIMES, adapter, git, make_project, payload, rule_module

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="в Windows runtime запускают вручную"
)

RUNTIME = "harness-runtime"
RULE = "runtime-autostart"
FAILED = "runtime-autostart-failed"
# Сборка идёт внутри workspace, чтобы rustup прочитал его `rust-toolchain.toml` (issue #1441).
BUILD = "`cd native/harness-runtime && cargo build --release`"
COORDINATOR = ".harness/orchestration/coordinator.py"
REUSED: Mapping[str, object] = {"status": "reused"}
FAKE = """#!/bin/bash
{
  printf 'ARGS'; printf ' %s' "$@"; printf '\\n'
  env | sed 's/^/ENV /'
} >> "$FAKE_RECORD"
printf '%s\\n' "${FAKE_ANSWER:-}"
exit "${FAKE_CODE:-0}"
"""


def _program(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(FAKE, encoding="utf-8")
    path.chmod(0o755)
    return path


class Checkout:
    """Проект с исходниками runtime, его сборкой и сессией Claude Code в нём."""

    def __init__(self, base: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = make_project(base / "project", {"a.txt": "a\n"})
        self.workspace = self.root / "native/harness-runtime"
        self.crate = self.workspace / "crates" / RUNTIME
        self.binary = self.workspace / "target/release" / RUNTIME
        self.bin = base / "bin"
        self.record = base / "record.txt"
        self.patch = monkeypatch
        self.bin.mkdir()
        # Настоящий harness-runtime разработчика тест не запускает.
        found = os.environ["PATH"].split(os.pathsep)
        found = [name for name in found if not (Path(name) / RUNTIME).exists()]
        monkeypatch.setenv("PATH", os.pathsep.join([str(self.bin), *found]))
        monkeypatch.setenv("FAKE_RECORD", str(self.record))
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(self.root))

    def built(self) -> Checkout:
        """Свежая сборка: бинарник новее исходников, перечисленных в dep-info."""
        source = self.crate / "src/main.rs"
        for path, text in (
            (source, "fn main() {}\n"),
            (self.workspace / "Cargo.toml", "[workspace]\n"),
            (self.workspace / "Cargo.lock", "version = 4\n"),
            (self.crate / "Cargo.toml", "[package]\n"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            os.utime(path, (1000, 1000))
        _program(self.binary)
        os.utime(self.binary, (2000, 2000))
        dependencies = f"{self.binary}: {str(source).replace(' ', chr(92) + ' ')}\n"
        (self.binary.parent / "harness-runtime.d").write_text(
            dependencies, encoding="utf-8"
        )
        return self

    def touch(self, path: Path) -> None:
        """Файл изменился после сборки."""
        os.utime(path, (3000, 3000))

    def command(self, checkout: Path | None = None) -> str:
        path = (checkout or self.root) / COORDINATOR
        return f'python3 "{path}" --repo x dispatch status'

    def run(
        self,
        command: str | None = None,
        event: str = "PreToolUse",
        answer: Mapping[str, object] = REUSED,
        code: int = 0,
        cwd: Path | None = None,
        **extra: object,
    ) -> guard.Verdict:
        """Вердикт правила на событие Claude Code."""
        self.patch.setenv("FAKE_ANSWER", json.dumps(answer))
        self.patch.setenv("FAKE_CODE", str(code))
        call: tuple[str, dict[str, object]] | None = None
        if event == "PreToolUse":
            call = ("Bash", {"command": command or self.command()})
        raw = payload("claude", event, str(cwd or self.root), call, extra)
        claude, root = adapter("claude"), str(self.root)
        given = claude.event(event, json.loads(raw), os.environ, root, root)
        verdicts = guard.evaluate(given, "standard", True)
        return next(found for found in verdicts if found.hook_id == RULE)

    def calls(self) -> list[str]:
        """Аргументы запусков бинарника с прошлой проверки."""
        if not self.record.exists():
            return []
        lines = self.record.read_text(encoding="utf-8").splitlines()
        self.record.unlink()
        return [line[5:] for line in lines if line.startswith("ARGS ")]


def _refused(verdict: guard.Verdict, *words: str) -> None:
    """Правило предупредило модель и человека и назвало причину."""
    assert (verdict.decision, verdict.reason) == ("warn", FAILED)
    assert verdict.context == verdict.notice
    for word in words:
        assert word in verdict.notice


def _silent(verdict: guard.Verdict) -> bool:
    """Правило промолчало."""
    said = (verdict.message, verdict.context, verdict.notice)
    return verdict.decision == "allow" and not any(said)


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Checkout:
    return Checkout(tmp_path / "own", monkeypatch)


def test_a_coordinator_command_connects_its_owner(checkout: Checkout) -> None:
    root, ensure = checkout.built().root, f"ensure --repo {checkout.root} --session"

    assert _silent(checkout.run("git status && make lint"))
    assert _silent(checkout.run(session_id="a b; rm -rf /"))
    assert checkout.calls() == []

    checkout.patch.setenv("CLAUDE_PID", "4242")
    assert _silent(checkout.run())
    checkout.patch.delenv("CLAUDE_PID")
    assert _silent(checkout.run(agent_id="a7"))
    # Worktree задачи работает с runtime основного checkout.
    worktree = root / ".harness/.sandboxes/worktrees/w"
    git(root, "worktree", "add", "-q", "-b", ISSUE, str(worktree))
    assert _silent(checkout.run(f"python3 {COORDINATOR} status", cwd=worktree))
    assert checkout.calls() == [
        f"{ensure} session-1 --owner-pid 4242",
        f"{ensure} session-1 --agent a7",
        f"{ensure} session-1",
    ]


def test_the_answer_of_the_runtime_reaches_the_person(checkout: Checkout) -> None:
    checkout.built()
    log = "/run/x.serve.log"

    started = checkout.run(answer={"status": "started", "pid": 913, "log": log})
    assert started.decision == "allow"
    assert "913" in started.notice and log in started.notice

    error, remedy = "the store has a newer schema", "[protocol_unsupported] update"
    refusal = {"status": "refused", "exit_code": 2, "error": error, "remedy": remedy}
    _refused(checkout.run(answer={**refusal, "log": log}, code=2), error, remedy, log)
    late = {"status": "timeout", "seconds": 40, "log": log}
    _refused(checkout.run(answer=late, code=2), "40", log)
    _refused(checkout.run(answer={}, code=7), "кодом 7")


def test_only_the_runtime_of_the_session_project_is_started(
    checkout: Checkout, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    foreign = Checkout(tmp_path / "foreign", monkeypatch).built()
    monkeypatch.setenv("FAKE_RECORD", str(checkout.record))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(checkout.root))
    checkout.built()
    path = foreign.root / COORDINATOR

    _refused(checkout.run(checkout.command(foreign.root)), str(foreign.root))
    for command in (f"echo {path}", f"cd /tmp && echo {path} > /dev/null"):
        _refused(checkout.run(command, cwd=foreign.root), "не относится")
    assert _silent(checkout.run(event="Stop", cwd=foreign.root))
    assert checkout.calls() == []
    # Каталог события ИИ меняет сам, поэтому проект сессии называет не он.
    assert _silent(checkout.run(cwd=foreign.root))
    assert checkout.calls() == [f"ensure --repo {checkout.root} --session session-1"]

    for unset in ("", None):
        if unset is None:
            monkeypatch.delenv("CLAUDE_PROJECT_DIR")
        else:
            monkeypatch.setenv("CLAUDE_PROJECT_DIR", unset)
        _refused(checkout.run(), str(checkout.root), "не относится")
        assert _silent(checkout.run(event="Stop"))
    assert checkout.calls() == []


def test_the_runtime_gets_the_environment_of_the_application(
    checkout: Checkout,
) -> None:
    checkout.built()
    added = rule_module("runtime_autostart").HOOK_VARIABLES
    for name in set(added) - {"CLAUDE_PROJECT_DIR"}:
        checkout.patch.setenv(name, "77")
    checkout.patch.setenv("SECRET_TOKEN", "kept")

    checkout.run()

    lines = checkout.record.read_text(encoding="utf-8").splitlines()
    names = {line[4:].partition("=")[0] for line in lines if line.startswith("ENV ")}
    assert not names & set(added)
    assert {"SECRET_TOKEN", "PATH"} <= names


STALE: dict[str, Callable[[Checkout], object]] = {
    "source": lambda c: c.touch(c.crate / "src/main.rs"),
    "lock": lambda c: c.touch(c.workspace / "Cargo.lock"),
    "manifest": lambda c: c.touch(c.crate / "Cargo.toml"),
    "dep-info": lambda c: (c.binary.parent / "harness-runtime.d").unlink(),
}


@pytest.mark.parametrize("changed", STALE)
def test_a_stale_build_only_attaches(checkout: Checkout, changed: str) -> None:
    STALE[changed](checkout.built())
    attach = f"ensure --repo {checkout.root} --session session-1 --attach-only"

    absent = checkout.run(answer={"status": "not_running"}, code=3)
    _refused(absent, "устарела", BUILD)
    assert checkout.calls() == [attach]
    assert _silent(checkout.run())


def test_without_a_build_the_way_to_get_it_is_named(checkout: Checkout) -> None:
    _refused(checkout.run(), "не найден")
    # Проект без исходников берёт бинарник из PATH.
    _program(checkout.bin / RUNTIME)
    assert _silent(checkout.run())
    assert len(checkout.calls()) == 1

    checkout.workspace.mkdir(parents=True)
    (checkout.workspace / "Cargo.toml").write_text("[workspace]\n", encoding="utf-8")
    _refused(checkout.run(), "не собран", BUILD)
    assert checkout.calls() == []


def test_the_manual_start_stays_manual(checkout: Checkout) -> None:
    checkout.built()
    checkout.patch.setenv("SANDBOX_RUNTIME", "1")
    _refused(checkout.run(), "песочниц")
    checkout.patch.delenv("SANDBOX_RUNTIME")
    for name in ("win32", "cygwin", "msys"):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(rule_module("runtime_autostart").sys, "platform", name)
            assert _silent(checkout.run())
    assert checkout.calls() == []


def test_the_end_of_a_turn_releases_the_owner(checkout: Checkout) -> None:
    checkout.touch(checkout.built().crate / "src/main.rs")
    release = f"release --repo {checkout.root} --session session-1"

    for event, agent in (("Stop", ""), ("Stop", "a1"), ("SubagentStop", "a1")):
        assert _silent(checkout.run(event=event, code=1, agent_id=agent))

    assert checkout.calls() == [release, release, f"{release} --agent a1"]


def test_only_claude_code_starts_the_runtime() -> None:
    """Правило опирается на переменные сессии, которых у остальных ИИ нет."""
    for runtime in RUNTIMES:
        for event, profile in (("PreToolUse", "shell"), ("Stop", "")):
            found = rule_module("guard_rules").for_event(runtime, event, profile)
            assert (RULE in {rule.hook_id for rule in found}) is (runtime == "claude")
