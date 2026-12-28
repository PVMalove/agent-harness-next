"""Bubblewrap around the two kinds of foreign processes: a repro program and a reviewer command.

A repro sees `/usr`, the language runtimes and its own work directory, and has no network. A
reviewer needs the network and its own configuration, so it sees the host read-only, except for the
repository, the corpus, the holdout and the reports, which are hidden. There is no run without
bubblewrap: a failed probe raises `SandboxUnavailable`.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from harness.errors import HarnessError
from harness.health.isolated_runner import launch

from .corpus import Case
from .programs import HOLDS, NETWORK, Execution, ProgramRunner, Toolchains, tail

INNER_WORK = "/work"
INNER_CHECKOUT = "/tmp/review"
INNER_OUTPUT = "/tmp/review-output"
INNER_INSTRUCTIONS = "/tmp/review-instructions"
REPRO_NAMES = {"python": "repro.py", "csharp": "Repro.cs"}
PROBE_TIMEOUT_SECONDS = 30
# The sandbox replaces these roots with its own empty ones.
_REPLACED = (Path("/tmp"), Path("/run"))
_SYSTEM_LINKS = ("bin", "sbin", "lib", "lib64")
_NETWORK_PROBE = "import socket\nsocket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
_HIDDEN_PROBE = (
    'for path; do if [ -d "$path" ]; then [ -z "$(ls -A "$path")" ] || exit 1; '
    'else [ ! -s "$path" ] || exit 1; fi; done'
)
_COMMON = ["--die-with-parent", "--new-session", "--cap-drop", "ALL"]


class SandboxUnavailable(HarnessError):
    """This host cannot isolate a foreign process."""


def _unavailable(problem: str) -> SandboxUnavailable:
    return SandboxUnavailable(
        problem,
        remedy="run on Linux with bubblewrap and unprivileged user namespaces, "
        "outside any other sandbox",
    )


def _bwrap() -> str:
    found = shutil.which("bwrap") if sys.platform == "linux" else None
    if found is None:
        raise _unavailable("bubblewrap is not installed")
    return found


def repro_argv(bwrap: str, work: Path, runtimes: Sequence[Path], status_fd: int) -> list[str]:
    """The wrapper of a repro: the root is bubblewrap's own empty tmpfs."""
    argv = [bwrap, "--ro-bind", "/usr", "/usr"]
    for name in _SYSTEM_LINKS:
        path = Path("/") / name
        if path.is_symlink():
            argv += ["--symlink", os.readlink(path), str(path)]
        elif path.is_dir():
            argv += ["--ro-bind", str(path), str(path)]
    for runtime in runtimes:
        argv += ["--ro-bind", str(runtime), str(runtime)]
    return [
        *argv, "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
        "--bind", str(work), INNER_WORK, "--chdir", INNER_WORK,
        "--unshare-all", *_COMMON, "--json-status-fd", str(status_fd), "--",
    ]


@dataclass(frozen=True)
class BwrapIsolation:
    """`programs.Isolation` for a repro."""

    bwrap: str
    runtimes: tuple[Path, ...]

    def inner(self, work: Path) -> str:
        """The work directory is always at one path."""
        return INNER_WORK

    def argv(self, work: Path, status_fd: int) -> list[str]:
        """The bubblewrap wrapper."""
        return repro_argv(self.bwrap, work, self.runtimes, status_fd)


class ReproSandbox(Protocol):
    """Runs a repro against a clean copy of one version."""

    def run(self, case: Case, version: str, source: str) -> Execution: ...


@dataclass(frozen=True)
class GuardedReproSandbox:
    """Runs a repro through a guarded `ProgramRunner`."""

    runner: ProgramRunner

    def run(self, case: Case, version: str, source: str) -> Execution:
        """The outcome of the repro on the runner's own copy of the version."""
        program = (REPRO_NAMES[case.language], source.encode("utf-8", errors="replace"))
        return self.runner.run(
            case.language, case.version_files(version), program, case.timeout_seconds
        )

    def probe(self) -> None:
        """Prove that a program runs and that a socket ends it."""
        for source, expected in (("pass\n", HOLDS), (_NETWORK_PROBE, NETWORK)):
            program = (REPRO_NAMES["python"], source.encode("utf-8"))
            result = self.runner.run("python", {}, program, PROBE_TIMEOUT_SECONDS)
            if result.outcome != expected:
                raise _unavailable(
                    f"the repro sandbox probe gave {result.outcome} instead of {expected}: "
                    + tail(result.output)
                )


def _outside_usr(paths: Sequence[str]) -> tuple[Path, ...]:
    found = {Path(os.path.realpath(path)) for path in paths}
    return tuple(sorted(path for path in found if not path.is_relative_to("/usr")))


def bwrap_repro_sandbox(toolchains: Toolchains) -> GuardedReproSandbox:
    """The real repro sandbox, proven by its probe."""
    runtimes = [sys.base_prefix]
    if toolchains.dotnet is not None:
        runtimes.append(os.path.dirname(toolchains.dotnet.path))
    isolation = BwrapIsolation(_bwrap(), _outside_usr(runtimes))
    sandbox = GuardedReproSandbox(ProgramRunner(toolchains, isolation, guarded=True))
    sandbox.probe()
    return sandbox


@dataclass(frozen=True)
class AgentMounts:
    """The host directories of one reviewer session."""

    checkout: Path
    output: Path
    instructions: Path


class AgentIsolation(Protocol):
    """How a reviewer command reaches the host."""

    def inner(self, mounts: AgentMounts) -> tuple[str, str, str]:
        """The checkout, output and instructions directories as the command sees them."""
        ...

    def check(self, writable: Sequence[Path]) -> None:
        """Refuse a writable path that the command could not reach."""
        ...

    def argv(
        self, mounts: AgentMounts, writable: Sequence[tuple[Path, Path]], status_fd: int
    ) -> list[str]:
        """The wrapper in front of the command; `writable` pairs a copy with its original path."""
        ...


def _below(path: Path, roots: Sequence[Path]) -> bool:
    return any(path != root and path.is_relative_to(root) for root in roots)


def agent_argv(
    bwrap: str,
    mounts: AgentMounts,
    writable: Sequence[tuple[Path, Path]],
    hidden: Sequence[Path],
    status_fd: int,
) -> list[str]:
    """The wrapper of a reviewer: hidden roots are mounted after every writable bind."""
    argv = [
        bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run",
        # The resolver configuration of systemd hosts: /etc/resolv.conf points there.
        "--ro-bind-try", "/run/systemd/resolve", "/run/systemd/resolve",
    ]
    for copy, path in writable:
        argv += ["--bind", str(copy), str(path)]
    for path in hidden:
        if _below(path, hidden) or _below(path, _REPLACED):
            continue
        if path.is_dir():
            argv += ["--tmpfs", str(path)]
        elif path.exists():
            argv += ["--ro-bind", "/dev/null", str(path)]
    return [
        *argv, "--tmpfs", "/tmp",
        "--bind", str(mounts.checkout), INNER_CHECKOUT,
        "--bind", str(mounts.output), INNER_OUTPUT,
        "--ro-bind", str(mounts.instructions), INNER_INSTRUCTIONS,
        "--chdir", INNER_CHECKOUT,
        "--unshare-user", "--unshare-ipc", "--unshare-pid", "--unshare-uts",
        *_COMMON, "--json-status-fd", str(status_fd), "--",
    ]


@dataclass(frozen=True)
class BwrapAgent:
    """`AgentIsolation` through bubblewrap; `hidden` roots are empty inside."""

    bwrap: str
    hidden: tuple[Path, ...]

    def inner(self, mounts: AgentMounts) -> tuple[str, str, str]:
        """Fixed neutral paths."""
        return INNER_CHECKOUT, INNER_OUTPUT, INNER_INSTRUCTIONS

    def check(self, writable: Sequence[Path]) -> None:
        """A writable path inside a hidden or replaced root is refused."""
        covered = (*self.hidden, *_REPLACED)
        for path in writable:
            if path in covered or _below(path, covered):
                raise SandboxUnavailable(
                    f"writable path {path} is inside a root that the sandbox hides",
                    remedy="move it out of the repository, the corpus, the reports, /tmp and /run",
                )

    def argv(
        self, mounts: AgentMounts, writable: Sequence[tuple[Path, Path]], status_fd: int
    ) -> list[str]:
        """The bubblewrap wrapper; `check` has accepted the writable paths."""
        return agent_argv(self.bwrap, mounts, writable, self.hidden, status_fd)

    def probe(self) -> None:
        """Prove that every hidden root is empty inside the sandbox."""
        with tempfile.TemporaryDirectory(prefix="review-") as scratch:
            base = Path(scratch)
            mounts = AgentMounts(base / "a", base / "b", base / "c")
            for path in (mounts.checkout, mounts.output, mounts.instructions):
                path.mkdir()
            command = ["/bin/sh", "-c", _HIDDEN_PROBE, "sh", *map(str, self.hidden)]
            log = base / "log.txt"
            result = launch(
                lambda fd: [*self.argv(mounts, (), fd), *command],
                env={"PATH": "/usr/bin:/bin"},
                log=log,
                timeout=PROBE_TIMEOUT_SECONDS,
            )
            if not result.started or result.exit_code != 0:
                output = log.read_text(encoding="utf-8", errors="replace")
                raise _unavailable(f"the reviewer sandbox probe failed: {tail(output)}")


def bwrap_agent(hidden: Sequence[Path]) -> BwrapAgent:
    """The real reviewer sandbox, proven by its probe."""
    # The temporary directory holds the copies of `writable_paths`, which may include hidden files.
    roots = dict.fromkeys(path.resolve() for path in (*hidden, Path(tempfile.gettempdir())))
    agent = BwrapAgent(_bwrap(), tuple(path for path in roots if path not in _REPLACED))
    agent.probe()
    return agent
