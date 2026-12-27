"""Conservative text heuristic that recognises an infrastructure failure in a blocked report.

It only widens what `batch resume-stop` may *propose*: the human approval, the clean worktree,
the report without code and the retry budget still gate recovery. Any sign of a code, test,
scope or requirements problem wins over an infrastructure sign, and unknown text stays unknown.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from pathlib import Path

from harness.orchestration.core.utils import JsonObject

# Order matters: the first matching category names the failure.
INFRASTRUCTURE_PATTERNS = (
    ("rate-limit", r"\b429\b|rate[- ]?limit|too many requests"),
    (
        "capacity",
        r"(?:provider|model|runtime|account|service) (?:is )?(?:at|out of|lacks?) capacity"
        r"|insufficient capacity|capacity (?:exhausted|unavailable|limit)"
        r"|no capacity available|capacity error",
    ),
    (
        "service-unavailable",
        r"service (?:is )?unavailable|provider (?:is )?unavailable"
        r"|temporarily unavailable|(?:http(?:/\d(?:\.\d)?)?|status(?: code)?)[\s:=]*503\b",
    ),
    ("timeout", r"timed? ?out|\btimeout\b|deadline exceeded"),
    (
        "network",
        r"connection (?:reset|refused|aborted|closed)|\beconn\w*|network (?:error|unreachable)"
        r"|temporary failure in name resolution|tls handshake|broken pipe"
        r"|dns error|failed to lookup address information|tunnel error"
        r"|could not resolve host|name or service not known",
    ),
    (
        "runtime-crash",
        r"(?:worker|session|runtime|process|adapter) (?:crashed|died|was killed|exited unexpectedly"
        r"|terminated unexpectedly)|segmentation fault|out of memory|\boom\b",
    ),
    ("resources", r"no space left|disk full|quota exceeded"),
    (
        "service",
        r"(?:docker|container|daemon|api|server|service|runtime) (?:is )?(?:unavailable|not running"
        r"|unreachable|down)|\b50[234]\b|overloaded",
    ),
)
# Anything about the work itself: never recovered as an environment failure.
CODE_DEFECT_PATTERNS = (
    r"assert(?:ion)?",
    r"tests? (?:failed|failing)|failing tests?",
    r"\blint\b|\bmypy\b|type ?check|syntax ?error|compil",
    r"merge conflict|\bconflicts?\b",
    r"requirements?|ambiguous|clari(?:fy|fication)",
    r"out of scope|prohibited|forbidden|not allowed",
)


def classify(*texts: object) -> JsonObject | None:
    """The infrastructure category, matched pattern and source text, or None when unsure."""
    joined = "\n".join(text for text in texts if isinstance(text, str) and text.strip())
    lowered = joined.lower()
    if not lowered or any(re.search(p, lowered) for p in CODE_DEFECT_PATTERNS):
        return None
    for category, pattern in INFRASTRUCTURE_PATTERNS:
        match = re.search(pattern, lowered)
        if match:
            return {
                "method": "heuristic",
                "category": category,
                "matched": match.group(0),
                "text": joined[:500],
            }
    return None


# The environment refused a write (issue #769): an outer sandbox's read-only /tmp, for example. A
# permission error counts only on an absolute path outside the repository, where the candidate's
# code cannot be at fault.
READ_ONLY_PATTERN = re.compile(
    r"read-only file system|\berofs\b|\[errno 30\]", re.IGNORECASE
)
PERMISSION_PATTERN = re.compile(
    r"permission denied:?\s*['\"]?(/[^'\"\s]+)", re.IGNORECASE
)
# Exact signatures of a QA environment that cannot build or start the runtime (#1015). They are
# checked before the code-defect signs, which would read cargo's `could not compile` as a compile
# error: a missing linker and an over-long socket path (runtime_client.py, ipc/src/paths.rs).
EXACT_ENVIRONMENT_PATTERNS = (
    ("missing-linker", re.compile(r"error: linker `[^`]+` not found", re.IGNORECASE)),
    (
        "socket-path-too-long",
        re.compile(
            r"socket path \S+ is (?:longer than \d+ bytes|\d+ bytes long; the limit is \d+)",
            re.IGNORECASE,
        ),
    ),
)
# A failed-test summary line (pytest's `FAILED <id> - <reason>`); each must name an environment sign.
FAILURE_LINE = re.compile(r"^(?:FAILED|ERROR)\b")


def _outside(path: str, repo: Path) -> bool:
    root = os.path.normpath(repo)
    return os.path.commonpath([os.path.normpath(path), root]) != root


def _environment_sign(line: str, repo: Path) -> tuple[str, str] | None:
    match = READ_ONLY_PATTERN.search(line)
    if match:
        return "read-only-filesystem", match.group(0)
    match = PERMISSION_PATTERN.search(line)
    if match and _outside(match.group(1), repo):
        return "permission-denied", match.group(0)
    return None


def classify_environment(text: object, repo: Path) -> JsonObject | None:
    """The environment category of a failed check's output, or None when the code may be at fault.

    An exact environment signature wins first. Otherwise any code-defect sign wins, and so does a
    failed-test line without an environment sign: a real test failure next to the environment one
    still routes to a developer retry.
    """
    if not isinstance(text, str) or not text.strip():
        return None
    for category, pattern in EXACT_ENVIRONMENT_PATTERNS:
        match = pattern.search(text)
        if match:
            return {
                "method": "heuristic",
                "category": category,
                "matched": match.group(0),
                "text": text[:500],
            }
    lowered = text.lower()
    if any(re.search(p, lowered) for p in CODE_DEFECT_PATTERNS):
        return None
    signs = []
    for line in text.splitlines():
        sign = _environment_sign(line, repo)
        if sign is not None:
            signs.append(sign)
        elif FAILURE_LINE.match(line.strip()):
            return None
    if not signs:
        return None
    category, matched = signs[0]
    return {
        "method": "heuristic",
        "category": category,
        "matched": matched,
        "text": text[:500],
    }


# Categories a runtime adapter or probe may name in a structured field, and the HTTP statuses
# that name one; both are evidence, unlike the text heuristic above.
STRUCTURED_CATEGORIES = frozenset(
    {category for category, _ in INFRASTRUCTURE_PATTERNS} | {"runtime-unavailable"}
)
_STATUS_CATEGORIES = {429: "rate-limit", 503: "service-unavailable"}


def _structured(
    category: str, field: str, value: object, failure: Mapping[str, object]
) -> JsonObject:
    return {
        "method": "structured",
        "category": category,
        "field": field,
        "value": value,
        "text": str(failure.get("error", ""))[:500],
    }


def classify_runtime_failure(failure: Mapping[str, object] | None) -> JsonObject | None:
    """Classify structured runtime fields before falling back to the text heuristic.

    Capacity, rate-limit and service-unavailable stay distinct.  A structured category is evidence
    supplied by the adapter or a runtime probe; a free-form message remains a heuristic and never
    proves by itself that a worker exited.
    """
    if not isinstance(failure, Mapping):
        return None
    for field in ("category", "kind"):
        value = failure.get(field)
        if isinstance(value, str):
            category = value.strip().lower().replace("_", "-").replace(" ", "-")
            if category in STRUCTURED_CATEGORIES:
                return _structured(category, field, value, failure)
    status = failure.get("status_code")
    if isinstance(status, str) and status.isdigit():
        status = int(status)
    if isinstance(status, int) and status in _STATUS_CATEGORIES:
        return _structured(_STATUS_CATEGORIES[status], "status_code", status, failure)
    return classify(
        failure.get("error"), failure.get("message"), failure.get("details")
    )


def is_platform_infrastructure_failure(*texts: object) -> bool:
    """Return True only when ``texts`` indicate an infrastructure failure, never a code defect."""
    return classify(*texts) is not None


def classify_for_platform_breaker(*texts: object) -> JsonObject | None:
    """Return structured infrastructure classification for ``platform_breaker``, or ``None``."""
    classified = classify(*texts)
    if classified is None:
        return None
    return {**classified, "is_infrastructure": True}
