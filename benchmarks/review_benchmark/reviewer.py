"""An external command as a reviewer: its configuration, its isolated start and its answer."""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from harness.health.isolated_runner import launch

from . import fields
from .fields import FieldError
from .record import Agent, Finding, Usage, parse_budget
from .sandbox import INNER_CHECKOUT, AgentIsolation, AgentMounts

ANSWER_NAME = "findings.json"
ANSWER_LIMIT_BYTES = 4 * 1024 * 1024
_CONFIG_KEYS = frozenset(
    {
        "label", "model", "runtime", "command", "tools", "instruction_paths",
        "writable_paths", "masked_paths", "budget",
    }
)
# These variables name the repository or the caller's session.
_DROPPED_ENVIRONMENT = (
    "OLDPWD", "VIRTUAL_ENV", "PYTHONPATH", "CLAUDE_PROJECT_DIR", "XDG_RUNTIME_DIR",
)


@dataclass(frozen=True)
class CommandConfig:
    """The configuration file of a reviewer or an adjudicator."""

    agent: Agent
    command: tuple[str, ...]
    instructions: tuple[Path, ...]
    writable: tuple[Path, ...]
    masked: tuple[Path, ...]


def load_config(path: Path) -> CommandConfig:
    """Read the configuration; relative paths count from the directory of the file."""
    data = fields.obj(fields.read_json(path, path.name), "config", _CONFIG_KEYS)

    def paths(key: str) -> tuple[Path, ...]:
        return tuple(
            (path.parent / Path(item).expanduser()).resolve()
            for item in fields.texts(data[key], f"config.{key}")
        )

    command = fields.texts(data["command"], "config.command")
    if not command:
        raise fields.refuse("config.command", "must not be empty")
    instructions = paths("instruction_paths")
    for item in instructions:
        if not item.is_file():
            raise fields.refuse("config.instruction_paths", f"{item} is not a file")
    names = fields.texts(data["instruction_paths"], "config.instruction_paths")
    agent = Agent(
        label=fields.text(data["label"], "config.label"),
        model=fields.text(data["model"], "config.model"),
        runtime=fields.text(data["runtime"], "config.runtime"),
        tools=fields.texts(data["tools"], "config.tools"),
        instructions=tuple(
            (name, fields.sha256_file(item)) for name, item in zip(names, instructions, strict=True)
        ),
        budget=parse_budget(data["budget"], "config.budget"),
    )
    return CommandConfig(
        agent, command, instructions, paths("writable_paths"), paths("masked_paths")
    )


@dataclass(frozen=True)
class Answer:
    """What a command left behind: a JSON value, or the reason why there is none."""

    value: object
    reason: str | None
    duration_ms: int


def _special_files(directory: str, names: list[str]) -> list[str]:
    """Sockets, pipes and devices of a running tool: they have no content to copy."""
    modes = {name: os.lstat(os.path.join(directory, name)).st_mode for name in names}
    return [
        name
        for name, mode in modes.items()
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode) or stat.S_ISLNK(mode))
    ]


def _copy(source: Path, destination: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, destination, symlinks=True, ignore=_special_files)
    else:
        shutil.copy2(source, destination)


@dataclass(frozen=True)
class AgentCommand:
    """Runs the configured command once per checkout, always in a fresh session.

    `initial` holds the content of every writable path at the start of the run, by its position.
    A session gets a copy of it, so it neither sees another session nor changes the host.
    """

    config: CommandConfig
    isolation: AgentIsolation
    initial: Path

    def run(self, checkout: Path) -> Answer:
        """Start the command in the checkout and read the JSON file it wrote."""
        with tempfile.TemporaryDirectory(prefix="review-", ignore_cleanup_errors=True) as scratch:
            mounts = AgentMounts(checkout, Path(scratch) / "output", Path(scratch) / "instructions")
            mounts.output.mkdir()
            mounts.instructions.mkdir()
            for index, path in enumerate(self.config.instructions, start=1):
                shutil.copyfile(path, mounts.instructions / f"{index}-{path.name}")
            copies = Path(scratch) / "writable"
            _copy(self.initial, copies)
            writable = [
                (copies / str(index), path) for index, path in enumerate(self.config.writable)
            ]
            started = time.monotonic()
            result = launch(
                lambda fd: [
                    *self.isolation.argv(mounts, writable, fd),
                    *self.config.command,
                ],
                env=self._environment(mounts),
                log=Path(scratch) / "log.txt",
                timeout=self.config.agent.budget["timeout_seconds"],
            )
            duration = round((time.monotonic() - started) * 1000)
            if result.timed_out:
                return Answer(None, "timeout", duration)
            if result.exit_code != 0:
                return Answer(None, "command-failed", duration)
            value, reason = _read_answer(mounts.output / ANSWER_NAME)
            return Answer(value, reason, duration)

    def _environment(self, mounts: AgentMounts) -> dict[str, str]:
        checkout, output, instructions = self.isolation.inner(mounts)
        env = {
            name: value for name, value in os.environ.items() if name not in _DROPPED_ENVIRONMENT
        }
        env.update(
            PWD=checkout,
            TMPDIR="/tmp",
            REVIEW_CHECKOUT=checkout,
            REVIEW_FINDINGS_PATH=f"{output}/{ANSWER_NAME}",
            REVIEW_INSTRUCTIONS_DIR=instructions,
        )
        return env


def prepare_command(
    config: CommandConfig, isolation: AgentIsolation, initial: Path
) -> AgentCommand:
    """Check the writable paths and copy them to the new directory `initial` for a whole run."""
    isolation.check(config.writable)
    initial.mkdir()
    for index, path in enumerate(config.writable):
        try:
            _copy(path, initial / str(index))
        except OSError as exc:  # shutil.Error too
            raise fields.refuse("config.writable_paths", f"{path} cannot be copied: {exc}") from exc
    return AgentCommand(config, isolation, initial)


def _read_answer(path: Path) -> tuple[object, str | None]:
    try:
        info = path.lstat()
    except OSError:
        return None, "answer-missing"
    # A symlink would make this process read a host file for the command.
    if not stat.S_ISREG(info.st_mode) or info.st_size > ANSWER_LIMIT_BYTES:
        return None, "answer-invalid"
    try:
        return fields.read_json(path, ANSWER_NAME), None
    except FieldError:
        return None, "answer-invalid"


@dataclass(frozen=True)
class Review:
    """One completed or failed review of a checkout."""

    findings: tuple[Finding, ...]
    usage: Usage
    reason: str | None
    duration_ms: int


class Reviewer(Protocol):
    """Reviews one blind checkout."""

    def review(self, checkout: Path) -> Review: ...


@dataclass(frozen=True)
class CommandReviewer:
    """A reviewer behind an external command."""

    command: AgentCommand

    def review(self, checkout: Path) -> Review:
        """Findings of the command; an invalid answer makes the session incomplete."""
        answer = self.command.run(checkout)
        if answer.reason is not None:
            return Review((), Usage(), answer.reason, answer.duration_ms)
        try:
            findings, usage = parse_answer(answer.value)
        except FieldError:
            return Review((), Usage(), "answer-invalid", answer.duration_ms)
        return Review(findings, usage, None, answer.duration_ms)


def parse_answer(value: object) -> tuple[tuple[Finding, ...], Usage]:
    """Validate `{findings[], usage|null}`; a path below the checkout becomes relative."""
    data = fields.obj(value, "answer", frozenset({"findings", "usage"}))
    findings = []
    for item in fields.items(data["findings"], "answer.findings"):
        if isinstance(item, dict) and isinstance(item.get("file"), str):
            item = {**item, "file": _relative(item["file"])}
        findings.append(Finding.from_json(item, "answer.findings[]"))
    return tuple(findings), Usage.from_json(data["usage"], "answer.usage")


def _relative(name: str) -> str:
    return name.removeprefix(f"{INNER_CHECKOUT}/").removeprefix("./")
