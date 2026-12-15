"""Toolchain-specific heuristics and environment remedies separated from pure auto-policy routing."""

from __future__ import annotations

import re

from harness.orchestration import verification_plan
from harness.orchestration.core.constants import ReportCheckResult
from harness.orchestration.core.utils import JsonObject

QA_ENVIRONMENT_REMEDY = (
    "the QA environment refused a write outside the candidate's code, so a developer retry cannot "
    "fix it: give QA a writable temporary directory (run qa run outside the outer sandbox, or with "
    "TMPDIR under .harness/.sandboxes/), then a human re-runs QA on the same candidate with "
    "batch rewind --to qa"
)

# A QA environment that cannot build or start the runtime (#1015) needs its own fix.
QA_ENVIRONMENT_REMEDIES: dict[str, str] = {
    "missing-linker": (
        "cargo found no linker in the QA environment, so a developer retry cannot fix it: install "
        "a C toolchain (cc) in the QA environment, then a human re-runs QA on the same candidate "
        "with batch rewind --to qa"
    ),
    "socket-path-too-long": (
        "the runtime socket path in the QA environment is longer than the Unix limit, so a "
        "developer retry cannot fix it: set a short absolute XDG_RUNTIME_DIR (or TMPDIR) for QA, "
        "then a human re-runs QA on the same candidate with batch rewind --to qa"
    ),
    # Keyed by the failure domain the runtime recorded on the failed gate stage (#1096).
    "tooling": (
        "a gate command was not found or not executable in the QA environment (exit 126/127): "
        "install it in the QA image, rebuild, repeat dispatch propose (the image id is pinned), "
        "then a human re-runs QA on the same candidate with batch rewind --to qa"
    ),
    "timeout": (
        "a gate command ran past the QA command timeout: raise "
        "execution_policy.qa_command_timeout_seconds or speed up the QA environment, then a "
        "human re-runs QA on the same candidate with batch rewind --to qa"
    ),
}

# pytest exits with code 4 on a usage error, before any test runs (issue #1272).
USAGE_ERROR_EXIT = re.compile(
    r"\bexit(?:ed)?[\s_]*(?:with\s+)?(?:code|status)?\s*[:=]?\s*4\b", re.IGNORECASE
)

PLAN_CONFIGURATION_REMEDY = (
    "a verification plan stage failed before its tests ran (pytest exit code 4, a usage "
    "error), so a developer retry cannot fix it: batch create froze the stage; fix "
    "verification_plan_policy or the script its stage runs, then a human plans the batch "
    "again with batch abandon and batch create --supersedes"
)


def is_pytest_usage_error_row(row: JsonObject) -> bool:
    """Whether a verification-plan check row reflects a pytest CLI usage error (exit code 4)."""
    return (
        row.get("kind") == verification_plan.PYTEST_KIND
        and row.get("result") == ReportCheckResult.FAIL
        and bool(USAGE_ERROR_EXIT.search(str(row.get("evidence", ""))))
    )


def qa_environment_remedy(category: str) -> str:
    """Return the operator remedy for a classified QA environment failure category."""
    return QA_ENVIRONMENT_REMEDIES.get(category, QA_ENVIRONMENT_REMEDY)
