"""Build and run one oracle or repro program next to the code of one case version.

The exit code is the protocol: 10 with a marker line means a broken invariant, 0 means it holds.
Any other end (import, compilation, exception) is `error` and never counts as the defect.
The program runs next to the compiled code only: with the sources at hand it could recognise a
version by its text or hash and report a defect without calling the code.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from harness.health.isolated_runner import Launch, launch

HOLDS, VIOLATED, TIMEOUT, NETWORK, ERROR = "holds", "violated", "timeout", "network", "error"
OUTCOMES = (HOLDS, VIOLATED, TIMEOUT, NETWORK, ERROR)
EXIT_VIOLATED = 10
BUILD_TIMEOUT_SECONDS = 240
PROGRAM_MEMORY_BYTES = 1024**3
# MSBuild and the compiler are several processes that need more than a program does.
BUILD_MEMORY_BYTES = 4 * 1024**3
SUPPORT = Path(__file__).resolve().parent / "support"
HELPERS = {"python": "invariant.py", "csharp": "Invariant.cs"}
_MARKER = re.compile(r"^INVARIANT-VIOLATED: ([^:\s]+): ", re.M)
# Checks the program and writes a .pyc, which Python imports without its source, for every other
# file. The header is that of an unchecked hash-based .pyc; the random hash makes each file unique.
_COMPILE_PYTHON = """\
import ast, importlib.util, marshal, os, sys
program, *names = sys.argv[1:]
with open(program, "rb") as handle:
    ast.parse(handle.read(), program)
for name in names:
    with open(name, "rb") as handle:
        code = compile(handle.read(), name, "exec", dont_inherit=True)
    with open(name + "c", "wb") as handle:
        header = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little") + os.urandom(8)
        handle.write(header + marshal.dumps(code))
"""
_PROJECT = """\
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>{framework}</TargetFramework>
    <AssemblyName>Case</AssemblyName>
    <RootNamespace>Case</RootNamespace>
    <Nullable>enable</Nullable>
    <ImplicitUsings>enable</ImplicitUsings>
    <UseAppHost>false</UseAppHost>
    <DebugType>none</DebugType>
  </PropertyGroup>
</Project>
"""
_NUGET = """\
<?xml version="1.0" encoding="utf-8"?>
<configuration>
  <packageSources>
    <clear />
  </packageSources>
</configuration>
"""


@dataclass(frozen=True)
class Dotnet:
    """An installed .NET SDK."""

    path: str
    version: str

    @property
    def framework(self) -> str:
        """The target framework this SDK builds without extra packages."""
        return f"net{self.version.split('.', 1)[0]}.0"


@dataclass(frozen=True)
class Toolchains:
    """The interpreters and SDKs that run the cases."""

    python: str
    dotnet: Dotnet | None

    def supports(self, language: str) -> bool:
        """True when a case of this language can be built here."""
        return language != "csharp" or self.dotnet is not None


def detect_toolchains() -> Toolchains:
    """This Python and the .NET SDK on PATH; a runtime without an SDK does not count."""
    python = os.path.realpath(sys.executable)
    found = shutil.which("dotnet")
    if found is None:
        return Toolchains(python, None)
    try:
        answer = subprocess.run(
            [found, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
            cwd=tempfile.gettempdir(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return Toolchains(python, None)
    version = answer.stdout.strip()
    if answer.returncode != 0 or re.match(r"\d+\.\d+\.\d+", version) is None:
        return Toolchains(python, None)
    return Toolchains(python, Dotnet(os.path.realpath(found), version))


class Isolation(Protocol):
    """How a command reaches the host: directly or through bubblewrap."""

    def inner(self, work: Path) -> str:
        """The path of the work directory as the command sees it."""
        ...

    def argv(self, work: Path, status_fd: int) -> list[str]:
        """The wrapper in front of the command; empty when there is none."""
        ...


class Direct:
    """No sandbox: only for the oracles of the corpus, which are trusted project code."""

    def inner(self, work: Path) -> str:
        """The host path itself."""
        return str(work)

    def argv(self, work: Path, status_fd: int) -> list[str]:
        """No wrapper."""
        return []


@dataclass(frozen=True)
class Execution:
    """How one program ended; `built` is False when it did not get as far as running."""

    outcome: str
    invariant_id: str | None = None
    output: str = ""
    built: bool = True


def classify(result: Launch, output: str) -> Execution:
    """Map the end of the process to an outcome; bwrap reports a signal as 128 + its number."""
    code = result.exit_code
    if result.timed_out or code in (-signal.SIGXCPU, 128 + signal.SIGXCPU):
        return Execution(TIMEOUT, output=output)
    if code in (-signal.SIGSYS, 128 + signal.SIGSYS):
        return Execution(NETWORK, output=output)
    if code == 0:
        return Execution(HOLDS, output=output)
    marker = _MARKER.search(output)
    if code == EXIT_VIOLATED and marker is not None:
        return Execution(VIOLATED, marker.group(1), output)
    return Execution(ERROR, output=output)


def write_files(directory: Path, files: Mapping[str, bytes]) -> None:
    """Write the files below the directory."""
    for name, content in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


@dataclass(frozen=True)
class ProgramRunner:
    """Runs a program in a fresh directory with only the compiled code, the helper and the program.

    `guarded` puts `support/guard.py` in front of the program and `support/watch.py`, which limits
    the memory, in front of the sandbox: every program that is not a part of the corpus must be
    guarded.
    """

    toolchains: Toolchains
    isolation: Isolation
    guarded: bool
    memory_bytes: int = PROGRAM_MEMORY_BYTES

    def run(
        self,
        language: str,
        files: Mapping[str, bytes],
        program: tuple[str, bytes],
        timeout_seconds: int,
    ) -> Execution:
        """Build and run `program` (file name, source) against `files`."""
        with tempfile.TemporaryDirectory(
            prefix="review-program-", ignore_cleanup_errors=True
        ) as scratch:
            work = Path(scratch) / "work"
            work.mkdir()
            # The program is written last: a candidate file can never replace the helper or it.
            helper = HELPERS[language]
            write_files(work, files)
            write_files(work, {helper: (SUPPORT / helper).read_bytes(), program[0]: program[1]})
            if self.guarded:
                write_files(work, {"guard.py": (SUPPORT / "guard.py").read_bytes()})
            inner = self.isolation.inner(work)
            if language == "csharp":
                build, command = self._csharp(work, inner)
            else:
                names = [f"{inner}/{name}" for name in (program[0], *sorted(files))]
                build = [self.toolchains.python, "-I", "-B", "-c", _COMPILE_PYTHON, *names]
                command = [self.toolchains.python, "-B", "-s", f"{inner}/{program[0]}"]
            log = Path(scratch) / "log.txt"
            built = self._launch(work, build, log, BUILD_TIMEOUT_SECONDS, BUILD_MEMORY_BYTES)
            if built.exit_code != 0:
                return Execution(ERROR, output=_read(log), built=False)
            log.unlink()
            for name in files:
                (work / name).unlink()
            shutil.rmtree(work / "obj", ignore_errors=True)
            if self.guarded:
                guard = f"{inner}/guard.py"
                command = [
                    self.toolchains.python, "-I", "-B", guard, str(timeout_seconds), *command
                ]
            result = self._launch(work, command, log, timeout_seconds, self.memory_bytes)
            return classify(result, _read(log))

    def _csharp(self, work: Path, inner: str) -> tuple[list[str], list[str]]:
        dotnet = self.toolchains.dotnet
        assert dotnet is not None, "the caller checks Toolchains.supports first"
        (work / "Case.csproj").write_text(
            _PROJECT.format(framework=dotnet.framework), encoding="utf-8"
        )
        (work / "nuget.config").write_text(_NUGET, encoding="utf-8")
        build = [
            dotnet.path, "build", f"{inner}/Case.csproj", "-c", "Release", "-o", f"{inner}/out",
            "--nologo", "-nodeReuse:false", "-p:UseSharedCompilation=false",
        ]
        return build, [dotnet.path, f"{inner}/out/Case.dll"]

    def _launch(
        self, work: Path, command: list[str], log: Path, timeout: float, memory: int
    ) -> Launch:
        inner = self.isolation.inner(work)
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "HOME": f"{inner}/.home",
            "DOTNET_CLI_HOME": f"{inner}/.home",
            "NUGET_PACKAGES": f"{inner}/.home/packages",
            # Without NUGET_SCRATCH NuGet reads Environment.UserName and hangs in bwrap without /etc/passwd.
            "NUGET_SCRATCH": f"{inner}/.home/scratch",
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_NOLOGO": "1",
            "DOTNET_EnableDiagnostics": "0",
            "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1",
            # The JIT otherwise reserves a huge memory file, which RLIMIT_FSIZE of the guard kills.
            "DOTNET_EnableWriteXorExecute": "0",
        }
        (work / ".home").mkdir(exist_ok=True)
        watch = (
            [self.toolchains.python, "-I", "-B", str(SUPPORT / "watch.py"), str(memory)]
            if self.guarded
            else []
        )
        return launch(
            lambda fd: [*watch, *self.isolation.argv(work, fd), *command],
            env=env,
            log=log,
            timeout=timeout,
        )


def _read(log: Path) -> str:
    return log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""


def tail(output: str, limit: int = 300) -> str:
    """The end of an output as one JSON-escaped line for a diagnostic."""
    return json.dumps(output.strip()[-limit:], ensure_ascii=False)
