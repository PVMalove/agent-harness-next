"""The offline validator of the corpus: the static layer, then both versions against the oracle."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from .corpus import CALIBRATION, CORRECT, FAULTY, LANGUAGES, Case, Diagnostic, load_corpus
from .programs import HOLDS, TIMEOUT, VIOLATED, Direct, Execution, ProgramRunner, Toolchains, tail

VERIFIED, INVALID, NOT_VERIFIED = "verified", "invalid", "not_verified"
SDK_MISSING = "dotnet-sdk-missing"
EXIT_VALID, EXIT_INVALID, EXIT_ENVIRONMENT = 0, 1, 3


@dataclass(frozen=True)
class CorpusReport:
    """What the validator found; `partial` marks a run over a subset of the languages."""

    diagnostics: tuple[Diagnostic, ...]
    statuses: dict[str, str]
    partial: bool

    @property
    def exit_code(self) -> int:
        """0 valid, 1 defective corpus, 3 the environment cannot verify every case."""
        if any(item.code != SDK_MISSING for item in self.diagnostics):
            return EXIT_INVALID
        return EXIT_ENVIRONMENT if self.diagnostics else EXIT_VALID


def _common_failure(version: str, result: Execution) -> tuple[str, str] | None:
    """An end that says nothing about the invariant: build, import, exception or timeout."""
    if not result.built:
        return "build-failed", f"{version}: {tail(result.output)}"
    if result.outcome == TIMEOUT:
        return "oracle-timeout", version
    if result.outcome not in (HOLDS, VIOLATED):
        return "oracle-error", f"{version}: {tail(result.output)}"
    return None


def _verify_case(case: Case, runner: ProgramRunner) -> list[Diagnostic]:
    """Run the oracle: `faulty` must break the labelled invariant, `correct` must keep it."""
    program = (case.oracle.name, case.oracle.read_bytes())
    found: list[tuple[str, str]] = []
    for version in (FAULTY, CORRECT):
        result = runner.run(
            case.language, case.version_files(version), program, case.timeout_seconds
        )
        failure = _common_failure(version, result)
        if failure is not None:
            found.append(failure)
        elif version == CORRECT:
            if result.outcome == VIOLATED:
                found.append(("correct-version-fails", tail(result.output)))
        elif result.outcome == HOLDS:
            found.append(("oracle-not-failing", "the oracle passes on the faulty version"))
        elif result.invariant_id != case.label.invariant_id:
            found.append(("oracle-invariant-mismatch", f"reported {result.invariant_id}"))
        elif re.search(case.expected_failure_pattern, result.output) is None:
            found.append(("oracle-pattern-mismatch", tail(result.output)))
    return [Diagnostic(code, message, case.case_id) for code, message in found]


def validate_corpus(
    root: Path,
    toolchains: Toolchains,
    *,
    languages: Sequence[str] = LANGUAGES,
    split: str = CALIBRATION,
) -> CorpusReport:
    """Validate the corpus at `root`; without the .NET SDK a C# pair is `not_verified`."""
    corpus, static = load_corpus(root, split)
    diagnostics = list(static)
    statuses = {item.case_id: INVALID for item in static if item.case_id is not None}
    runner = ProgramRunner(toolchains, Direct(), guarded=False)
    for case in corpus.cases if corpus is not None else ():
        if case.language not in languages:
            continue
        if not toolchains.supports(case.language):
            statuses[case.case_id] = NOT_VERIFIED
            diagnostics.append(
                Diagnostic(
                    SDK_MISSING, "install the .NET SDK to build and run this pair", case.case_id
                )
            )
            continue
        found = _verify_case(case, runner)
        statuses[case.case_id] = INVALID if found else VERIFIED
        diagnostics += found
    return CorpusReport(tuple(diagnostics), statuses, set(languages) != set(LANGUAGES))
