"""Wire constants of the console protocol that the server and the TUI client share: the protocol
version, the Home request types, the request and message limits and the JSON-string clipping that
keeps a reply below them, and the screen snapshot request types. Standard library only."""

from __future__ import annotations

import re

PROTOCOL_VERSION = 1
MAX_REQUEST_BYTES = 4096
MAX_ID_CHARS = 64
HOME_REQUEST = "home.snapshot"
HOME_PROBLEMS_REQUEST = "home.problems"
# The screen snapshots of Reports, Orchestration, Recovery and Container route; every reply is the
# first page of a JSON text the client completes with `snapshot.page`.
REPORTS_REQUEST = "reports.snapshot"
REPORT_REQUEST = "reports.report"
# The brief of one dispatch: its role, purpose, objective, scope and constraints, allowlisted.
BRIEF_REQUEST = "reports.brief"
TIMELINE_REQUEST = "reports.timeline"
ORCHESTRATION_REQUEST = "orchestration.snapshot"
LOCK_REQUEST = "orchestration.lock"
RECOVERY_REQUEST = "recovery.snapshot"
ROUTE_REQUEST = "container_route.snapshot"
PAGE_REQUEST = "snapshot.page"
# The Recovery and Container route views of the Web console: the same facts as `recovery.snapshot`
# and `container_route.snapshot`, drawn by the kernel view-models the TUI uses, paged like them.
RECOVERY_VIEW_REQUEST = "recovery.view"
ROUTE_VIEW_REQUEST = "container_route.view"
# The task board: the open specs and the board of one spec, paged like the screen snapshots.
TASK_BOARD_SPECS_REQUEST = "task_board.specs"
TASK_BOARD_REQUEST = "task_board.snapshot"
# The Diagnostics health report and the Harness screen: its state, drift and pipeline usage, and
# its maintenance facts apart, because sizing the cleanup plan is slow. Paged like the others.
DIAGNOSTICS_REQUEST = "diagnostics.snapshot"
HARNESS_REQUEST = "harness.snapshot"
MAINTENANCE_REQUEST = "harness.maintenance"
# The Harness screen of the Web console: the same state and drift as `harness.snapshot` with the
# pipeline usage counted on the server, one typed reply instead of the paged ledger.
HARNESS_OVERVIEW_REQUEST = "harness.overview"
# The Diagnostics features: the Harness feature registry with its states, dependencies, sources
# and settings rows, and the configuration digests a feature toggle writes against. One typed
# reply, read only: a toggle is the confirmed `configuration-apply` job.
FEATURES_REQUEST = "features.snapshot"
# The Repo Map screen: HEAD, its cached map, the tier, the parser bundle and the memory status.
REPO_MAP_REQUEST = "repo_map.snapshot"
# The FMEA screen: the failure modes of the shipped catalog with their domains and commands, the
# integrity of the catalog artifacts and the hook reason codes. Paged, read only.
FMEA_REQUEST = "fmea.snapshot"
# «Профили скиллов» of «Настройка»: `.harness/skill-profiles.json`, its lock sync state, the
# installed skills with their resolver dependencies and the start-context estimate. Paged.
SKILL_PROFILES_REQUEST = "skill_profiles.snapshot"
# «Коммиты» of «Ход работы»: the commits of one batch branch over its integration base, read in
# the batch worktree with Git, its uncommitted files and its publication state. Paged, uncached.
BATCH_COMMITS_REQUEST = "batch.commits"
# The repo map a Context Package of one batch recorded: seeds, files by graph step, the files
# beyond the graph depth, tier and budgets («Repo Map» of «Ход работы», task mode of Repo Map).
CONTEXT_MAP_REQUEST = "context_package.map"
# «Review benchmark» (ADR 0055): the runs with their `review-benchmark-report.v1`, the findings of
# one run for the human adjudication and the comparison of two runs. Paged; only the run list is
# cached. A decision is written by the `review-benchmark-adjudicate` job, never by a request.
REVIEW_BENCHMARK_REQUEST = "review_benchmark.snapshot"
REVIEW_FINDINGS_REQUEST = "review_benchmark.findings"
REVIEW_COMPARE_REQUEST = "review_benchmark.compare"
# A run directory, as the benchmark's runner names it: no other path reaches the storage.
REVIEW_RUN_ID = r"[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}"
# «Открыть проект»: the installation state of the served project and the candidate projects, each
# with the command that starts the Web console there; the server never switches its project.
OPEN_PROJECT_REQUEST = "open_project.snapshot"
# «Справка»: the console guide in the requested language, split into its sections.
HELP_REQUEST = "help.snapshot"
# «Обновить Harness»: the installed harness, the package version and the drift report, and the
# diff of one file the drift report lists against what `harness update` writes there.
UPDATE_HARNESS_REQUEST = "update_harness.snapshot"
UPDATE_DIFF_REQUEST = "update_harness.diff"
# «Настройка»: the configuration files with their secrets masked and their digests, the version
# store, a pending transaction and the runtime adapter preview; never written or recovered.
CONFIGURATION_REQUEST = "configuration.snapshot"
# A saved version `configuration.snapshot` may select, as the version store names it.
CONFIGURATION_VERSION_ID = r"[0-9]{8}T[0-9]{6}Z-[a-f0-9]{12}"
# AI advice in «Настройка»: a CLI check that never invokes a model, an advice request about one
# parameter sent only on an explicit button press, and its cancellation. An ask is bounded by
# ADVICE_TIMEOUT_SECONDS, a check by CHECK_TIMEOUT_SECONDS.
ADVISOR_CHECK_REQUEST = "advisor.check"
ADVISOR_ASK_REQUEST = "advisor.ask"
ADVISOR_CANCEL_REQUEST = "advisor.cancel"
ADVICE_TIMEOUT_SECONDS = 90
CHECK_TIMEOUT_SECONDS = 15
# The longest project-relative path a request may name.
MAX_PATH_CHARS = 512
# Worker steps: one page of a dispatch's worker log from a byte offset the client keeps, and a
# stream of such pages in a subscription slot.
WORKER_STEPS_REQUEST = "worker.steps"
WORKER_SUBSCRIBE_REQUEST = "worker.subscribe"
# The launch facts and environment checks of one dispatch: the «Доступы» tab (#1388).
WORKER_CONTEXT_REQUEST = "worker.context"
# Structured console and runtime logs stream with server-side filters and inline pause/resume.
LOGS_SUBSCRIBE_REQUEST = "logs.subscribe"
LOGS_PAUSE_REQUEST = "logs.pause"
LOGS_RESUME_REQUEST = "logs.resume"
# How many diagnostics one `recovery.snapshot` may skip.
MAX_SKIPPED = 32

MESSAGE_BYTES = 300
ID_BYTES = 100
MESSAGE_LIMIT = 65536

_SHORT_ESCAPES = frozenset('"\\\b\f\n\r\t')

# json.loads accepts "\ud800"; the str cannot be encoded as UTF-8, so a reply carries it escaped.
_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def _wire_cost(char: str) -> int:
    """Bytes `char` takes inside a JSON string: a quote, a backslash or a short escape is two,
    any other control character and a lone surrogate (sent as `\\udXXX`) is six, everything
    else is its UTF-8 length."""
    if char in _SHORT_ESCAPES:
        return 2
    if char < " " or _LONE_SURROGATE.match(char):
        return 6
    return len(char.encode("utf-8"))


def _clip(text: str, limit: int) -> str:
    """The longest prefix of `text` that takes at most `limit` bytes as a JSON string."""
    used = 0
    for index, char in enumerate(text[:limit]):
        used += _wire_cost(char)
        if used > limit:
            return text[:index]
    return text[:limit]
