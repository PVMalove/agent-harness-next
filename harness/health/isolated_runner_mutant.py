"""One test against one mutant: the `finding_ref` format, the mutant lookup and the combined answer.

`isolated_runner.run_test(..., mutant_ref=...)` loads this module lazily (docs/adr/0054, section 6).
The mutation core belongs to `backend-orchestration`, so a project without it gets a refusal.
"""

from __future__ import annotations

import os
import re
import stat
import time
import warnings
from collections.abc import Callable, Sequence
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Protocol

from . import isolated_runner
from .isolated_runner import Mutant, Outcome, Refused

if TYPE_CHECKING:
    from harness.orchestration.mutation.model import MutantCandidate
    from harness.orchestration.mutation.registry import MutationAdapter

# `<file>:<mutant_fingerprint>`, both verbatim from a `mutants[]` record of mutation-report.v1. No
# segment is empty, '.' or '..'. The first character excludes every protected top-level directory.
# test-author-guard.py repeats this pattern; a test keeps the two equal.
FINDING_REF_PATTERN = re.compile(
    r"(?!(?:[^:]*/)?\.{0,2}[/:])"
    r"(?P<file>[A-Za-z0-9_][A-Za-z0-9_./-]{0,254}):(?P<fingerprint>[0-9a-f]{64})"
)
# The language selection point: the source suffix selects the mutation adapter.
ADAPTERS = {".py": "python-ast", ".cs": "stryker-net"}
# The only exit code of a killed mutant, as in the python-ast adapter.
KILLED_EXIT_CODE = 1
MIN_MUTANT_SECONDS = 30.0
CANDIDATE_MULTIPLIER = 3.0


class RunOnce(Protocol):
    """One sandboxed run of the selected test."""

    def __call__(
        self,
        mutant: Mutant | None = None,
        private_zones: bool = False,
        timeout: float | None = None,
    ) -> Outcome: ...


def finding_ref(file: str, fingerprint: str) -> str | None:
    """The reference of one report record; None when its path does not fit the format."""
    reference = f"{file}:{fingerprint}"
    return reference if FINDING_REF_PATTERN.fullmatch(reference) else None


def mutant_timeout(candidate_seconds: float) -> float:
    """The time limit of the mutant run: a mutant often loops, so it follows the candidate."""
    return min(
        isolated_runner.TIMEOUT_SECONDS,
        max(MIN_MUTANT_SECONDS, CANDIDATE_MULTIPLIER * candidate_seconds),
    )


def load_mutant(repo: Path, reference: str) -> Mutant:
    """The single mutant `reference` names; `repo` must be resolved. Raises `Refused`."""
    match = FINDING_REF_PATTERN.fullmatch(reference)
    if match is None:
        raise Refused("mutant_ref_invalid")
    file = match["file"]
    adapter = ADAPTERS.get(PurePosixPath(file).suffix)
    if adapter is None:
        raise Refused("language_not_supported")
    settings = isolated_runner.load_settings(repo)
    zones = isolated_runner.write_zones(repo, settings.test_paths)
    _check_source(repo, file, zones)
    return Mutant(file, _mutated_source(repo, file, match["fingerprint"], adapter))


def _check_source(repo: Path, file: str, zones: Sequence[Path]) -> None:
    """Only a regular file reached without symlinks and outside the test zones can be mutated."""
    path = repo
    parts = file.split("/")
    for index, part in enumerate(parts):
        path = path / part
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            raise Refused("mutant_not_found") from None
        expected = stat.S_ISREG if index == len(parts) - 1 else stat.S_ISDIR
        if not expected(mode):
            raise Refused("mutant_ref_invalid")
    if any(zone in path.parents for zone in zones):
        raise Refused("mutant_ref_invalid")


def _mutated_source(repo: Path, file: str, fingerprint: str, adapter: str) -> bytes:
    """The file with the mutant applied.

    Equal expressions of one symbol share a fingerprint. The first by `stable_key` is the one that
    `plan_mutants` samples, so the reference still names exactly one mutant.
    """
    try:
        from harness.orchestration.mutation.model import MutationError
        from harness.orchestration.mutation.python_ast import apply_mutant
        from harness.orchestration.mutation.registry import adapter_for
    except ImportError:
        raise Refused("mutation_unavailable") from None
    if adapter == "stryker-net":
        return _mutated_csharp_source(
            repo, file, fingerprint, adapter_for, apply_mutant, MutationError
        )
    matches = [
        item
        for item in adapter_for(adapter).discover(repo, [file])
        if item.fingerprint == fingerprint
    ]
    if not matches:
        raise Refused("mutant_not_found")
    try:
        source = apply_mutant(
            (repo / file).read_bytes(), min(matches, key=lambda item: item.stable_key)
        )
        # unittest exits with 1 on a SyntaxError, which would look like a killed mutant.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            compile(source, file, "exec")
    except (OSError, SyntaxError, ValueError):
        raise Refused("mutant_not_found") from None
    return source


def _mutated_csharp_source(
    repo: Path,
    file: str,
    fingerprint: str,
    adapter_for: Callable[[str], MutationAdapter],
    apply_mutant: Callable[[bytes, MutantCandidate], bytes],
    mutation_error: type[Exception],
) -> bytes:
    """Apply a C# mutant via registered ``stryker-net`` or the built-in stdlib fallback."""
    from . import isolated_runner_csharp

    raw = (repo / file).read_bytes()
    selected = None
    try:
        registered = adapter_for("stryker-net")
    except mutation_error:
        registered = None
    if registered is not None:
        adapter_matches = [
            item
            for item in registered.discover(repo, [file])
            if item.fingerprint == fingerprint
        ]
        if adapter_matches:
            selected = min(adapter_matches, key=lambda item: item.stable_key)
            try:
                source = apply_mutant(raw, selected)
                bom = 3 if source.startswith(b"\xef\xbb\xbf") else 0
                isolated_runner_csharp.parse_csharp(source[bom:].decode("utf-8"))
            except (OSError, UnicodeDecodeError, ValueError):
                raise Refused("mutant_not_found") from None
            return bytes(source)
    try:
        fallback_matches = [
            item
            for item in isolated_runner_csharp.discover_csharp_mutants(repo, file)
            if item.fingerprint == fingerprint
        ]
    except (OSError, UnicodeDecodeError, isolated_runner_csharp.CSharpParseError):
        raise Refused("mutant_not_found") from None
    if not fallback_matches:
        raise Refused("mutant_not_found")
    chosen = min(fallback_matches, key=lambda item: item.stable_key)
    try:
        source = isolated_runner_csharp.apply_csharp_mutant(raw, chosen)
        bom = 3 if source.startswith(b"\xef\xbb\xbf") else 0
        isolated_runner_csharp.parse_csharp(source[bom:].decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        raise Refused("mutant_not_found") from None
    return source


def mutant_refusal(repo: Path, reference: str) -> Outcome | None:
    """The refusal a run with this reference would get before any launch, or None."""
    try:
        load_mutant(repo.resolve(), reference)
    except Refused as refusal:
        return Outcome(None, "refused", refusal.reason, refusal.detail)
    return None


def author_task(mutant_ref: str | None) -> str:
    """The first sentence of a launcher prompt for the model that proposes the test edit."""
    if mutant_ref is None:
        return "Write one behavioral test using only the context below. "
    return (
        "Strengthen one existing test or add one new test, using only the context below; "
        "keep every existing test, assertion and parameter case. "
    )


def run_proposed_test(repo: Path, test_id: str, mutant_ref: str | None) -> Outcome:
    """The run of a launcher after it applied the proposed edit."""
    if mutant_ref is None:
        return isolated_runner.run_test(repo, test_id, readonly_tests=True)
    return isolated_runner.run_test(
        repo, test_id, mutant_ref=mutant_ref, readonly_tests=True
    )


def run_on_mutant(
    repo: Path,
    test_id: str,
    reference: str,
    run_once: RunOnce,
    *,
    private_zones: bool,
) -> Outcome:
    """Run the test on the candidate and, when it passes there, on the mutant."""
    try:
        mutant = load_mutant(repo, reference)
    except Refused as refusal:
        return Outcome(test_id, "refused", refusal.reason, refusal.detail)
    started = time.monotonic()
    candidate = run_once(private_zones=private_zones)
    if candidate.result == "refused":
        return candidate
    if candidate.result != "passed":
        return _answer(candidate, "candidate_failed", candidate.reason)
    outcome = run_once(
        mutant, private_zones, mutant_timeout(time.monotonic() - started)
    )
    if outcome.result == "refused":
        return outcome
    if outcome.result == "passed":
        return _answer(outcome, "mutant_survived", "green_on_mutant")
    if outcome.result == "timeout":
        return _answer(outcome, "mutant_timeout", outcome.reason)
    if outcome.exit_code == KILLED_EXIT_CODE:
        return _answer(outcome, "killed_mutant", "red_on_mutant")
    return _answer(outcome, "mutant_error", outcome.reason)


def _answer(run: Outcome, result: str, reason: str) -> Outcome:
    """The combined answer keeps the exit code and the run id (the log) of the last run."""
    return Outcome(
        run.test_id, result, reason, exit_code=run.exit_code, run_id=run.run_id
    )
