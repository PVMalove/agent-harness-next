"""The `MutationAdapter` protocol and the registry of adapter factories (ADR 0054, section 2).

The core owns sampling, fingerprints, scoring, waivers, the cache and the report; an adapter owns
only its language: it finds candidates, hashes symbol bodies and executes mutants.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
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
