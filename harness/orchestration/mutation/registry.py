"""The `MutationAdapter` protocol and the registry of adapter factories (ADR 0054, section 2).

The core owns sampling, fingerprints, scoring, waivers, the cache and the report; an adapter owns
only its language: it finds candidates, hashes symbol bodies and executes mutants.
"""

from __future__ import annotations

import sys
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Protocol

from .model import AdapterIdentity, MutantCandidate, MutantResult, MutationError, MutationToolError


@dataclass(frozen=True)
class ExecutionLimits:
    """Time limits of one run; a mutant gets `min(cap, max(min, multiplier * baseline))` seconds."""

    stage_timeout_seconds: int
    per_mutant_min: int
    multiplier: float
    cap: int
    baseline_runs: int = 1


@dataclass(frozen=True)
class AdapterRuntime:
    """Where a runner executes an adapter: the project interpreter and a scratch directory.

    With a runtime the workspace is a disposable checkout: the adapter mutates its files in place,
    restores each one and writes every temporary file to ``scratch``. A copy would not do there: an
    editable install of the interpreter imports the checkout, never the copy.
    """

    python: Path
    scratch: Path


@dataclass(frozen=True)
class ExecutionResult:
    """Outcomes of executed mutants and the fingerprints the stage timeout left unexecuted."""

    results: tuple[MutantResult, ...]
    not_executed: tuple[str, ...]


class MutationAdapter(Protocol):
    """A language adapter the engine drives."""

    name: str
    suffixes: tuple[str, ...]

    def identity(self) -> AdapterIdentity:
        """The tool, its version and the runtime."""
        ...

    def operator_ids(self) -> tuple[str, ...]:
        """Every operator the adapter can apply."""
        ...

    def discover(self, workspace: Path, files: Sequence[str]) -> list[MutantCandidate]:
        """Mutant candidates of the given repository-relative files."""
        ...

    def symbol_body_sha256(self, workspace: Path, path: str, symbol: str) -> str | None:
        """The sha256 of a symbol's current source, or `None` when the symbol is gone."""
        ...

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        """Run each mutant against its covering tests; `workspace` ends with its original bytes."""
        ...


AdapterFactory = Callable[[AdapterRuntime | None], MutationAdapter]


def _python_ast(runtime: AdapterRuntime | None) -> MutationAdapter:
    from .python_ast import PythonAstAdapter

    return PythonAstAdapter(runtime)


def _cosmic_ray(runtime: AdapterRuntime | None) -> MutationAdapter:
    from .external import COSMIC_RAY, ExternalPythonAdapter

    return ExternalPythonAdapter(COSMIC_RAY, runtime)


def _mutmut(runtime: AdapterRuntime | None) -> MutationAdapter:
    if sys.platform == "win32":
        raise MutationToolError(
            "mutmut is not supported on Windows: its versions before 3.9.0 need os.fork, and the "
            "harness has not verified the later ones there",
            remedy="select python-ast or cosmic-ray in quality_metrics.mutation.tools.python, or "
            "run the harness on Linux or in WSL",
        )
    from .external import MUTMUT, ExternalPythonAdapter

    return ExternalPythonAdapter(MUTMUT, runtime)


_FACTORIES: dict[str, AdapterFactory] = {
    "python-ast": _python_ast,
    "cosmic-ray": _cosmic_ray,
    "mutmut": _mutmut,
}
# The languages of `quality_metrics.mutation.tools` by source suffix, in the order of a joint run.
_LANGUAGES = {".py": "python", ".cs": "csharp"}
# A tool the policy accepts before its adapter exists: its files stay an unsupported language.
# #1691 registers `stryker-net` and removes this constant.
_EXPECTED = {"csharp": "stryker-net"}


def register_adapter(name: str, factory: AdapterFactory) -> None:
    """Register an adapter factory under a new name; a repeated name is refused."""
    if name in _FACTORIES:
        raise MutationError(
            f"mutation adapter {name!r} is already registered",
            remedy="register the adapter under a name that is not taken",
        )
    _FACTORIES[name] = factory


def adapter_for(name: str, runtime: AdapterRuntime | None = None) -> MutationAdapter:
    """A new instance of the named adapter; without a ``runtime`` it works on a copy of the
    workspace with the current interpreter."""
    factory = _FACTORIES.get(name)
    if factory is None:
        raise MutationError(
            f"unknown mutation adapter {name!r}",
            remedy="use one of the registered adapters: " + ", ".join(sorted(_FACTORIES)),
        )
    return factory(runtime)


class _LanguageAdapters:
    """The adapters of several languages as one: each file goes to the adapter of its suffix."""

    def __init__(self, adapters: Sequence[MutationAdapter]) -> None:
        self._adapters = tuple(adapters)
        self.name = "+".join(item.name for item in adapters)
        self.suffixes = tuple(suffix for item in adapters for suffix in item.suffixes)

    def identity(self) -> AdapterIdentity:
        """The fields of every language, joined by `+` in the order of the languages."""
        items = [item.identity() for item in self._adapters]
        return AdapterIdentity(
            "+".join(item.tool for item in items),
            "+".join(item.tool_version for item in items),
            "+".join(item.runtime_name for item in items),
            "+".join(item.runtime_version for item in items),
        )

    def operator_ids(self) -> tuple[str, ...]:
        """The operators of every language."""
        return tuple(sorted({name for item in self._adapters for name in item.operator_ids()}))

    def discover(self, workspace: Path, files: Sequence[str]) -> list[MutantCandidate]:
        """The candidates of each file from the adapter of its language."""
        return [
            candidate
            for item in self._adapters
            for candidate in item.discover(
                workspace, [path for path in files if PurePosixPath(path).suffix in item.suffixes]
            )
        ]

    def symbol_body_sha256(self, workspace: Path, path: str, symbol: str) -> str | None:
        """The hash from the adapter of the file, or `None` when no adapter knows its language."""
        for item in self._adapters:
            if PurePosixPath(path).suffix in item.suffixes:
                return item.symbol_body_sha256(workspace, path, symbol)
        return None

    def execute(
        self,
        workspace: Path,
        mutants: Sequence[MutantCandidate],
        limits: ExecutionLimits,
        tests: Sequence[str],
    ) -> ExecutionResult:
        """Run the languages in turn within one stage timeout: each next adapter gets what the
        previous ones left, and without a remainder its mutants stay unexecuted."""
        started = time.monotonic()
        results: list[MutantResult] = []
        not_executed: list[str] = []
        for item in self._adapters:
            own = [mutant for mutant in mutants if PurePosixPath(mutant.path).suffix in item.suffixes]
            left = limits.stage_timeout_seconds - int(time.monotonic() - started)
            if own and left > 0:
                done = item.execute(workspace, own, replace(limits, stage_timeout_seconds=left), tests)
                results.extend(done.results)
                not_executed.extend(done.not_executed)
            else:
                not_executed.extend(mutant.fingerprint for mutant in own)
        return ExecutionResult(tuple(results), tuple(not_executed))


def select_adapter(
    tools: Mapping[str, str], files: Sequence[str], runtime: AdapterRuntime | None = None
) -> MutationAdapter:
    """The adapter of a run: `tools` names a tool per language, `files` are the changed production
    files.

    Only the tools of the changed languages are created, so a project without C# files needs no .NET.
    One language gives its own adapter, several give a joint one, and none gives the
    built-in `python-ast`: nothing is mutated, so no installed tool is needed.

    Raises:
        MutationError: The tool of a changed language has no adapter.
    """
    changed = {PurePosixPath(path).suffix for path in files}
    names = [
        tools[language]
        for suffix, language in _LANGUAGES.items()
        if suffix in changed
        and language in tools
        and (tools[language] in _FACTORIES or tools[language] != _EXPECTED.get(language))
    ]
    adapters = [adapter_for(name, runtime) for name in names or ["python-ast"]]
    return adapters[0] if len(adapters) == 1 else _LanguageAdapters(adapters)
