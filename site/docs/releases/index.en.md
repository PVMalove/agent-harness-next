---
title: Releases
description: Agent Harness Next releases.
toc_depth: 2
---

# Releases

A short change history: each release has a date, a summary of changes, and collapsed full
notes. The canonical list with assets is in [GitHub Releases](https://github.com/PVMalove/agent-harness-next/releases).
The [update guide](../guides/update.md) describes how to move to a new version.

<div class="ah-releases" markdown="1">

## v2.5.0 — 27 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 21 · Changed: 4 · Fixed: 17 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.5.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: a project can describe its own pipeline in `.harness/flows.json` with its own skills, roles, resource profiles and gates; the <a href="../guides/flow/build/">Custom skills and pipelines</a> guide shows how. UI tasks get the `frontend-developer` role, a three-axis review and PR preparation. New are the `/pilot` epic autopilot, structured logs and their viewer in the web console and the TUI.</p>

??? note "Full notes"

    **Added**

    - **[Project flow contract]:** The optional `.harness/flows.json` file of version `1` describes the resource catalog, profiles and flow graphs with a start stage, role and gate stages, transitions on fixed outcomes and finite cycle limits. The `harness flows` command and the `files.flows` check in `harness health` reject unknown roles, profiles and resources, wrong transitions, unreachable stages and a wrong `default_flow` before a run. Without the file the previous pipeline applies, and `harness update` does not overwrite an existing file. (#1164)
    - **[Resource profile in a worktree]:** The `harness worktree-profile` command gives a worktree separate managed links to the skills, rules and agents of a profile from `.harness/flows.json` for Claude Code and Codex, and `--reset` returns the full set; user entries in the discovery roots are kept, and a conflict stops the command before the first write. During a switch or after an interrupted one a worker refuses to start in that worktree, and `--recover` leaves the previous or the new profile. An explicitly empty profile `"resources": []` is now allowed and leaves the discovery roots empty; profile isolation is still not guaranteed for Claude Code. (#1165)
    - **[Immutable resource snapshots]:** `harness worktree-profile` points its links to a verified read-only resource snapshot with `provenance.json`, so a source edit no longer changes what the agent sees, and `.harness/flows.json` accepts installed resources and Git resources pinned by a full commit ID, without credentials in the URL, Git submodules or Git LFS. A worker refuses to start when its snapshot is damaged or missing, a repeated `--profile` restores it from the same bytes, and `harness resource-snapshots --prune` deletes only snapshots held by neither a worktree profile nor a run. (#1166)
    - **[Resource profile in health]:** The new `files.worktree_profile` check in `harness health` distinguishes the full set, a healthy profile, user entries in the profile roots, and a damaged or interrupted profile with a fix command, and lists the external discovery roots that the profile neither filters nor isolates. `files.discovery_links` no longer fails in a worktree with a profile; projects without a profile get the same results as before. (#1167)
    - **[Flow graph execution]:** The orchestrator executes the `.harness/flows.json` graph (or `--flow <name>` in `batch create`) and pins the graph, roles, profiles and resource snapshots in an immutable `flow_contract` before the first stage; stages run one at a time in a single worktree, each with a fresh worker after its profile is applied. Fixed outcomes and `max_visits` limits drive the transitions, the `batch gate` command resolves `human-approval`, and recovery and `batch rewind` use the original snapshot without migrating existing batches. (#1168)
    - **[Flow gates and retries]:** Flow transitions record the gate, time, available identity and run context; a stage without an explicit `blocked` transition keeps the reason and waits for resolution through `batch resume-stop`, an automatic retry runs only when it is confirmed safe (`flow.blocked`, `flow.retry-unsafe`), and delivery evidence is bound to a clean commit and voided when the candidate changes or after `batch rewind`. (#1169)
    - **[Project roles and resource dependencies]:** Project Markdown role manifests in `.harness/roles/` now set `mode`, `tools` and an optional `required_resources`; a missing required resource or an incompatible runtime stops the launch, while built-in roles and legacy manifests without dependencies behave as before. Limits of a project role that cannot be enforced are shown before the launch in `preflight`, `propose`, `create`, `decision-packet` and `dispatch send`, recorded in the batch history and displayed in reports, including a backward-compatible `batch auto-report`. (#1170)
    - **[Built-in backend flow]:** `harness flows <repo> --flow builtin-backend` and `batch create --flow builtin-backend` now select the built-in graph with the `architect`, `developer`, `code-review`, `qa` and `publish` stages, keeping the mandatory `backend-orchestration` checks and the previous behaviour of projects without `.harness/flows.json`. Running legacy batches are not migrated automatically, user configurations in `.harness/flows.json` cannot redefine the `builtin-backend` name, and `conflict-resolver` and `--kind bugfix` do not receive `default_flow`. (#1171)
    - **[The frontend-developer role]:** A built-in `frontend-developer` role with the `frontend-development` capability, a dependency on the pinned `modern-web-guidance` skill and a check of the pinned `modern-web-guidance@1.0.5` CLI instead of a floating `latest`; the existing `developer` role and the `builtin-backend` graph are unchanged. A missing skill, a wrong profile or a damaged CLI stops the launch with an explicit diagnosis and a preparation command. (#1172)
    - **[Three-axis frontend review]:** Independent read-only roles `review-standards`, `review-spec` and `review-unslop`, a shared deterministic `batch review-gate` on one revision with mandatory visual evidence for UI changes, and a pinned upstream Unslop (CC BY 4.0 and `CITATION.cff`). (#1173)
    - **[PR preparation role]:** A built-in read-only `pr-preparation` role checks the title, description, branches, ticket footer and the absence of auto-merge before a PR is opened. Opening a PR through `batch pr-handoff` is blocked without an explicit human confirmation `batch gate --candidate-commit <sha>` bound to the current clean revision and the latest preparation report. (#1175)
    - **[Frontend flow acceptance]:** A controlled end-to-end acceptance stand for the frontend flow checks the full development cycle, the three-axis review, a fix with `skill:unslop`, a repeated review, PR confirmation, both runtimes, visual evidence, recovery after an interruption and the absence of a backend-flow regression. (#1177)
    - **[Autopilot policy and logging]:** `.harness/orchestration.json` gains the `auto_pilot` approval policy (with the same safety limits as `auto`), an `autopilot_policy` section and a Serilog-like `logging` section that resolves `minimum_level.override` by the longest prefix. The Python and Rust implementations apply the same documented defaults and reject invalid fields, unknown levels, external sinks and non-positive rotation parameters; paired parity tests check the shared vectors. (#1591)
    - **[Console server logs]:** The console server initializes a single logger that redacts secrets before writing to the CLEF/SQLite sinks and the `/ws` stream, suppresses `stdout`/`stderr` output with `redirect_in_tui`, adds the `logs.subscribe` subscription with server-side filtering and `logs.pause`/`logs.resume` control under the `MAX_SUBSCRIPTIONS = 6` limit, logs the `/ws` lifecycle with an end-to-end `correlation_id`, and keeps the `1003`/`1011` close codes. (#1592)
    - **[Structured runtime telemetry]:** `harness-runtime` logs through `tracing` and `tracing-subscriber` with secrets redacted before writing, rotated CLEF/JSONL files in `.harness/.sandboxes/logs/runtime/`, a bounded `telemetry_logs` table in `telemetry.sqlite3` and level changes without a restart. Policy refusals are written at the `Warning`/`Error` levels with `source_context` and `correlation_id` and do not touch the `audit` table, and `redirect_in_tui` suppresses log output to `stderr`. (#1593)
    - **[Log viewer in the console]:** The “Orchestration” section of the web console has a “Logs” tab, and the TUI has a separate telemetry screen, with colors and unique glyphs for the `Verbose..Fatal` levels, live tail through `/ws`, pause, filters, expandable JSON `properties` and `exception`, a Saga tree, a stage strip with an explicit `Known=false` when there are no events, and navigation by `correlation_id` from “Work progress”. Copying a row keeps plain text without ANSI sequences. (#1594)
    - **[Single saga engine]:** A journaled `saga_steps` state machine for all seven operational loops protects against rollback after `pivot`, extends `audit::ACTIONS` to 18 sealed events and automatically cleans up orphaned `container_launch` objects when `harness-runtime serve` restarts. (#1595)
    - **[Epic autopilot mode]:** `harness-runtime serve` gains a singleton `auto_pilot` daemon with the `dev`/`stage`/`prod` profiles, sequential ticket execution and a strict ban on auto-merging the final PR into `base_branch`. Python orchestration gains head-pinned merges with `409` handling, `epic_reconcile` (`soft_defer` without spending `veto_breaker`), a cross-batch `platform_breaker`, checks of `max_fix_chain_steps` and untrusted autofix sources at the `WARNING` level, and the `saga_id`, `correlation_id` and `stage_strip` fields in `auto_report`. (#1596)
    - **[Telemetry coverage and level tests]:** The hierarchical `source_context` and the enrichment fields (`saga_id`, `step_id`, `epic_id`, `batch_id`, `dispatch_id`, `ticket`, `correlation_id`) are passed through a single `ContextVar` in `harness/orchestration` and `harness/console/backend`, and through the `state::saga`, `ipc`, `qa` and `supervisor` crates and the `harness-runtime` CLI; new `logging_levels` tests confirm that breaker refusals and failed checks are written at `Warning`/`Error` (not `Debug`) and redact secrets in every sink. (#1597)
    - **[“Sessions” panel]:** The “Work progress” screen can collapse and expand batches and remembers the state in `localStorage`, downloads the full batch log as a `.zip` with redacted secrets (`GET /api/batches/{batch_id}/logs.zip` and `manifest.json`), and has tighter vertical spacing in the session list. (#1622)
    - **[The `/pilot` autopilot and Saga extension]:** `AutopilotEngine::run_epic` is connected to a live `AutopilotController` (`crates/ipc/src/autopilot/`) under `autopilot.lock` with the `CliAutopilotTracker` adapter (`gh`, head-pinned `--match-head-commit`, the `merge_rebase` journal, redaction and the `worker_command` allowlist). New are the IPC operations `autopilot.start`, `autopilot.status`, `autopilot.stop` and `saga.status` (protocol `1.11`), the CLI commands `coordinator.py pilot start|status|stop` and `coordinator.py saga status`, the `/pilot` skill in `backend-orchestration`, and journaling of `QaRun` (`build_bundle`, `prepare_env`, `run_stages`, `collect_evidence`, `cleanup`) and `Recovery` (`paused`, `diagnosing`, `manual_hold`, `resumed_auto`) in `saga_steps`. The multi-step Python loops `TicketBatch` and `ReleaseCut` stay outside the Rust runtime and are observed through `saga.status`. The “Logs” tab of the web console (`LogsTab.tsx`, `ds-screen-orchestration.css`) combines the compact header and route strip of “Sessions” with accent nodes for the key events of “Events”. (#1654)

    **Changed**

    - **[Installation keeps the profile]:** `harness init`, `adopt` and `update` in a worktree with a resource profile leave its discovery roots and `.harness/flows.json` untouched; with an interrupted switch, an unreadable manifest or an installation path that matches a managed link they refuse before the first write and name the `harness worktree-profile` command. (#1167)
    - **[One fix task and repeated axes]:** Findings of all three review axes (`standards`, `spec`, `unslop`) are merged into one `frontend-developer` fix task that must close every item through `carried_item_closure`. `.harness/flows.json` validation checks for a separate fix profile with `skill:unslop`, the isolation of the regular development profile and a pass through every review axis in the fix cycle; `review-gate` supersedes the evidence of a rejected revision, rejects stale or changed reports and runs automatically in `batch auto-decide`. (#1174)
    - **[Variant B reports]:** On the “Session” tab of “Work progress” in the web console and the TUI, the “Итог” (“Result”) label is replaced with “Отчёт” (“Report”) for all seven roles. Raised blocks share a single collapse chevron and keep the raw text collapsed; reports have structured views (including the architect's 8 sections, developer risks and blockers, compact review findings, a progress bar and QA stage filters); the `verification` and `diagnostician` roles have icons and colors; and direct `/fast-implement` runs are shown with a badge without a coordinator batch. (#1616)
    - **[integration/orchestration sync]:** 12 merge conflicts were resolved when syncing `integration/orchestration` with `master` (`1debd757`) before the integration PR `#1672`. (#1673)

    **Fixed**

    - **[Release from a clean clone]:** The tracked `docs/settings/project.json` has a `release` object with `version_files: ["harness/VERSION", "pyproject.toml"]`, so `release_cut.py` finds both version files without `.harness/project.json`, and `harness health` takes this fallback into account. `release_cut.py apply` also synchronizes the local package version in the neighbouring `uv.lock` and lists it in `changed`, so `make lint` (`uv sync --locked`) passes without a manual `uv lock`. (#1588)
    - **[Vector search of standards]:** The new `harness standards rag-runtime-install` command installs `onnxruntime`, `tokenizers` and `numpy` with the versions and hashes from `uv.lock` into the Python that runs `harness`, so vector search of standards works without a manual package installation. The versions are pinned in the `standards-rag` group of `pyproject.toml`, `make` and the `environment.dev_env` check keep the installed group, and the `harness health` advice for missing packages names this command and the interpreter. (#1598)
    - **[Work progress and Antigravity]:** The web console and the Antigravity adapter now show the `Publisher` role for publications, refresh and link the `PR` stage with return arrows on a repeated `Developer`, align the compact vertical step strip, present Antigravity tool arguments and results informatively, and replace the technical `Turn end_turn` result with the model's final answer. (#1600)
    - **[Own worktree venv]:** If a ticket branch changes `uv.lock` or `pyproject.toml`, the `make` sync step replaces the `.harness/.venv` link with the worktree's own venv and synchronizes it by the worktree lock files without touching the venv of the main checkout. When the lock files match, the worktree still uses the link without another sync. (#1602)
    - **[Bugfix batch after verification]:** An accepted `verification` report of an unchanged candidate moves a bugfix batch from the `developer` stage to `code-review`, so code-review is created without a refusal after a `verification-infrastructure` retry. If the stage still lags behind the route, the refusal names this FMEA failure mode instead of advising another developer run, which used to loop the batch. (#1603)
    - **[Push with an explicit refspec]:** The `block-direct-master` hook no longer blocks `git push` from a checkout on a protected branch when every refspec explicitly names an unprotected target branch, including deletion through `--delete`, `-d` or `:<branch>`. A push without a refspec, with a `HEAD`/`@` target or an empty destination, `git commit` on a protected branch, and changing or deleting protected branches are still blocked. (#1606)
    - **[Line-by-line QA output]:** In the web console the output of QA stages with `runtime: antigravity` is shown line by line without joined lines, while output fragments of other Antigravity workers are still merged into readable blocks. The step stream subscription no longer fails with `collect_failed` when temporary QA stage files are renamed concurrently; on other exceptions the server writes a diagnosis without secrets, and the interface shows the error type next to the code. (#1608)
    - **[PR linked to its ticket]:** When opening a PR on GitHub, the `/to-pull-requests` skill now links the ticket in the `Development` section through `addCloseIssueReferences` if it is not yet in `closingIssuesReferences` (including PRs into `integration/*` and `release/*`). A linking failure prints a warning but does not undo the created PR, and `git-workflow.md` reflects the actual behaviour of the GitHub API. (#1610)
    - **[Diagnostics, map and settings]:** Diagnostics can run a single autofix through `--fix --check <id>` and honestly disables autofix for manual checks in the Web and TUI. A Repo Map rebuild bypasses the cache with `--no-cache` and shows the `utility_score` of starting files (1–10), and Settings can view and safely edit `.harness/standards.json`, with the limits and help texts of the `standards_rag` parameters. (#1615)
    - **[Check plan and console]:** The first `developer` no longer receives guessed tests from `expected_files` in `verification_commands`, so a mismatch with the actual diff does not stop the task with `not_run`. In the web console all remaining refresh buttons show loading until the request finishes, the start and Harness screens keep a single mascot loader, the mascot on the task board is 1.5 times smaller without the dark aura, the `ledger.json` format version (`v4`) and the `runtime.db` schema version (`v9`) are shown separately, and “Adapters and integrations” includes Gemini and Antigravity. (#1617)
    - **[Cleanup, TUI and `qa-gate` checks]:** `harness/cleanup.py` no longer deletes live telemetry files from `.harness/.sandboxes/logs/{runtime,console}/`, `TelemetryScreen` drops the conflicting `p` key binding (`Пауза`, “Pause”), `console/backend/server.py` no longer imports `DiscoveryBusyError` directly from the `infrastructure` layer, and the `tests/web/fixtures/configuration.json` fixture and the `ROLE_COLORS` / `_patch_id` tests are updated. (#1647)
    - **[Telemetry and the Windows build]:** `crates/telemetry/src/file_sink.rs` (`ensure_private_dir` and `is_safe_regular_target`) separates the `#[cfg(unix)]` and `#[cfg(not(unix))]` branches to remove the `clippy::needless_bool` error in the `runtime-ipc-windows` job. (#1652)
    - **[DNS diagnosis in QA]:** Clean-room QA preparation now recognizes `uv`/Rust network errors (`dns error`, `tunnel error`), adds standard availability probes of the egress proxy and an offline check of lock files, and records a confirmed environment failure as `qa-environment-failure` and an unconfirmed one with a reference to the FMEA entry `qa-preparation-unconfirmed` instead of an `abandon-dead-end` stop. (#1656)
    - **[Type checking on Windows]:** Platform checks around the system calls that verify the owner and access rights of console log and telemetry files are fixed; they used to fail static type checking in Windows CI. (#1658)
    - **[Bugfix rollback after a rebase]:** Accepting a `qa` report routed to `rebase` keeps `bugfix_stage` at `qa`, so the repeated `risk-assessment` and `qa` checks on the rebased commit do not reach a dead end. If a batch is already stuck at `publish` with `next_action = "qa"`, `stage_gate` reports the refusal with an FMEA code and a recovery command, and `batch rewind --to qa` recognizes the HEAD accepted from `rebaser` and rolls `bugfix_stage` back to `qa` or `developer` with recorded evidence. (#1661)
    - **[pr-preparation and web console tests]:** The hard-coded `APPROVAL_TS` and `NEW_APPROVAL_TS` timestamps in `tests/orchestration/test_pr_preparation_workflow.py` are replaced with dynamic UTC timestamps relative to `datetime.now(UTC)`, and the parameter counter in `tests/web/mockup-parity.spec.ts` is updated from `138` to `141` after the `tests/web/fixtures/configuration.json` changes. (#1670)
    - **[Windows CI after #1672]:** `sys.platform == "win32"` checks are added before the `os.geteuid()` calls in the `test_worktree_profiles.py` and `test_resource_snapshots.py` tests, and four Windows Integration tests are made portable (`test_frontend_developer_adapter_cli.py`, `test_unslop_pin.py`, `test_project_roles_compatibility.py`). (#1675)

## v2.4.0 — 22 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 10 · Changed: 1 · Fixed: 7 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.4.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: the `/fix-bug` bug-fix route with the `bugfix` batch kind, the `diagnostician` role, a red test and cause confirmation, and the release model: `changelog.d/` fragments, the `/release` command, `release/X.Y` branches and Sync-PRs. The `harness-runtime` store migrates to schema `v9`.</p>

??? note "Full notes"

    **Added**

    - **[ticket-impact test selection]:** QA of a `bugfix` batch runs the ticket's diff tests together with the tests of modules that import the changed code, and falls back to a full run when the impact is unknown or with `--qa-scope full`. Release Gate orders pair strictness as `full` > `ticket-impact` > `ticket-diff`, so evidence with a weaker selection never confirms a pair that requires a stricter one. (#1539)
    - **[Required changelog fragment]:** The `developer` skill and role add a `changelog.d/<issue>.md` fragment to every ticket PR except documentation-only PRs, and this repository's CI rejects a ticket PR without a fragment or with a `CHANGELOG.md` or version edit outside a release. (#1540)
    - **[Release command]:** The `/release [--line X.Y]` skill computes the version from changelog fragments, after the first confirmation creates the release ticket and branch with the assembled `CHANGELOG.md` section and the bumped version, opens the PR after the second confirmation and offers the Sync-PR chain; publication from `release/**` never marks an older line as Latest. (#1541)
    - **[/fix-bug command]:** `/fix-bug` fixes a `type::bug` or `type::hotfix` ticket: it picks the target branch by label and `--target`, after confirmation attaches the bug to an epic or creates `release/X.Y` from the line's tag, and drives the bugfix batch to publish, with a `patch`/`Fixed` changelog fragment in the candidate before QA. `/to-pull-requests --target` opens the PR into the bugfix batch target, and for `integration/*` and `release/*` the pair is confirmed by `ticket-impact` evidence. (#1542)
    - **[Bugfix batch in the console]:** The web console orchestration tabs show a bugfix batch's stages and target, the `red_test` result on base and on the candidate, the pair selection and the release gate state of a hotfix, while an ordinary batch looks as before. The console only reads the ledger and never changes it. (#1543)
    - **[Version providers]:** The release model reads and writes the version in `pyproject.toml`, `Cargo.toml`, `package.json`, `.csproj`, `gradle.properties` and `VERSION`. The `release` object in `.harness/project.json` sets the version files and the changelog; without it, autodetection takes the single file found and stops with a list when there are several. (#1534)
    - **[release/* branches]:** Hooks block a direct commit and push to `release/*` as they do for `base_branch` and `integration/*`, but allow the push that creates a `release/X.Y` branch absent on the remote for the first hotfix of a line. (#1535)
    - **[bugfix batch kind]:** `batch create --kind bugfix` drives a bug through its own stage machine from the diagnostician to publish, and a transition out of stage order is rejected. (#1536)
    - **[Changelog fragments]:** A ticket PR describes its change with a `changelog.d/<issue>.md` fragment carrying a version bump and a category, and a release assembles the fragments into a `CHANGELOG.md` section and computes the version from the highest bump. (#1537)
    - **[diagnostician role]:** A `bugfix` batch starts with the diagnostician, who writes a red test. A test that is green on base is rejected, and the developer starts only after the `confirm-cause` decision, which the `auto` policy takes itself when the cause matches and which always waits for a human for a hotfix. (#1538)

    **Changed**

    - **[Store schema v9]:** On first open, `harness-runtime` migrates `state/runtime.db` from schema `v8` to `v9` for `bugfix` batches. A runtime of the previous version does not open a `v9` database, so a rollback is possible only by restoring a copy of the `v8` database. (#1536)

    **Fixed**

    - **[Waiting for an exited worker]:** `dispatch wait` reports `startup_failed` or `worker_exited_without_report` at once when a supervised worker exits without a report, instead of waiting until `--timeout`. (#1529)
    - **[QA directory cleanup]:** QA no longer fails with `PermissionError` after its checks when a test left a read-only directory in the temporary checkout: cleanup opens access to the parent directory and removes its contents. (#1530)
    - **[Runtime autostart test]:** The `harness-runtime` autostart check in a temporary project no longer fails without the installed `harness` package: the test installation places `.harness/health/runtime_build.py`, as `harness init` does. (#1569)
    - **[Repeated bugfix-batch diagnostician]:** A repeated diagnostician continues the issue branch from the previous diagnostician's commit and no longer hits a `dispatch preflight` refusal, and `batch red-test` records a skipped or unbuilt test as `not-runnable`, not `green`. (#1576)
    - **[qa-gate hooks without python]:** The `record-qa-gate-pass.sh`, `require-qa-gate.sh` and `mark-qa-gate-passed.sh` hooks look for `python3` first and then `python`, so the qa-gate mark is recorded in an environment with only `python3`. Without an interpreter, the hook blocks the action with a clear message instead of exit code 127. (#1577)
    - **[Adapter tests in QA]:** `qa run` no longer breaks the worker adapter tests: they do not inherit `HARNESS_EXECUTOR=docker` from the container executor and check host behavior, as in a local run. (#1579)
    - **[Test skip without runtime]:** The repeated bugfix-batch diagnostician test is now skipped without a built `harness-runtime`, like the other runtime tests, instead of failing. (#1581)

## v2.3.0 — 21 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 5 · Changed: 2 · Fixed: 3 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.3.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: the architect and the developer get a library of engineering standards for Python and C# with local hybrid Standards RAG search and the `standards_rag` setting. The web console "Settings" screen gets visual editors and resizable panels, and `ContextPackage` ranks starting files by usefulness when they exceed the ceiling.</p>

??? note "Full notes"

    **Added**

    - **[Engineering standards library]:** Normative standards packs (`standards-core`, `standards-python`, `standards-csharp`) are added, together with the validated `.harness/standards.json` config, local `replace`/`extend` overrides, a deterministic standards slot in `ContextPackage` projected by role (`architect`, `developer`, `code-review`, `test-author`) and a local hybrid Standards RAG (SQLite FTS5 + ONNX `intfloat/multilingual-e5-small`, `rag_lock.json`, the commands `standards search`, `rag-install`, `eval`, `index --rebuild-cache`, and the non-blocking checks `standards.rag` and `standards.rag_model`). (#1462, #1467, #1557)
    - **[standards_rag settings]:** `harness/project/project.schema.json`, `validate_project_json` and the web console settings wizard get the optional `standards_rag` section (`enabled`, `top_k`, `min_recall_at_5`, `max_noise_ratio`). (#1566)
    - **[Visual editors and resizing in "Settings"]:** The visual `AssignmentPlansEditor` for `assignment_plans`, a single `ObjectJsonEditor` with a `JSON` toggle for every `object` block (`extensions`, `provider_profiles` and others), a **"Cards" / "Text"** card mode for lists, and draggable dividers for the width of the JSON structure tree and JSON preview and the height of the AI chat, saved in `localStorage`, are added. (#1566)
    - **[Assignee on the task board and spinners]:** Task board cards and the task modal show the `assignee` login (GitHub/GitLab); refresh and check buttons across the console now use `RefreshButton` with a spinner. (#1566)
    - **[site/ documentation]:** A separate section "Engineering standards library for the architect and the developer" (RU/EN) and a description of the new web console features are added. (#1566)

    **Changed**

    - **[Starting file usefulness score]:** When `max_starting_files` is exceeded, `ContextPackage` ranks files on a deterministic `1..10` scale (`score_starting_file`) and prefers working code over `__init__.py` and lock files; when all seeds fit, their original order is kept. (#1467, #1557)
    - **[Consistent and localized "Settings" screen]:** Empty `умолч: —` captions and the inactive "Default" button for `default === null` are removed, the gap between the settings and the AI chat is narrowed, toolbars are aligned, and English translations are added to `ds.en.json`. (#1566)

    **Fixed**

    - **[Antigravity log in "Progress"]:** Antigravity is shown as a structured source in the legend (`Claude Code, Antigravity: структура`), consecutive streamed `output` chunks are merged into one readable block, and the duplicated tool prefix (`read_file: completed`) is shortened. (#1566)
    - **["PRs per day" analytics]:** The orchestration screen enriches PR data with cached bulk tracker requests (`enrich_pr_timings`, 60 s cache) deduplicated by `pr_url`, combined with the background `asyncio.to_thread(build_derived)`. (#1566)
    - **[False auto-retry on a clean code-review]:** A `code-review` report with `recommendation: "accept"` and only `info` findings no longer starts an automatic `developer-retry`. (#1555)

## v2.2.3 — 15 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 3 · Changed: 4 · Fixed: 13 · Security: 6 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.2.3">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: `harness-runtime` moves to Rust `1.100.1`, security and soundness findings are closed in IPC, worktrees, the QA container, the store and Windows FFI, and the store migrates to schema `v8`. Repo Map and Context Package build the task map from seeds, and `batch auto-decide` stops on non-converging and late review findings instead of spending the developer-retry budget.</p>

??? note "Full notes"

    **Added**

    - **[Ticket duration in the console]:** The "All tickets" table of the orchestration tab has a "Duration" column: a finished batch shows the time from creation to completion in the "Age" column format, and a batch in progress shows a dash. The console server takes the completion time from the ledger audit log. (#1428)
    - **[Cargo manifest edges]:** Repo Map links the root workspace `Cargo.toml` to member manifests, and a package manifest to `src/lib.rs`, `src/main.rs` and `[[bin]]`, so the files of a Rust task are reachable from its seeds without parsing `mod` and `use`. (#1425)
    - **[context_seeds field]:** An Architect report may name `context_seeds`, files the developer must read beyond `commit_plan`. After accept, the developer gets a new Context Package on the same snapshot, and `report submit` rejects a glob, an untracked or Repo Map policy-denied path, and an overflow of the starting-file ceiling. (#1425)

    **Changed**

    - **[Rust 1.100.1 for harness-runtime]:** Building `harness-runtime` from source requires Rust `1.100.1` (Edition 2024) instead of `1.89`: run `rustup update` and rebuild the local `harness-qa:local` image from the updated `Dockerfile.qa`. (#1358, #1364)
    - **[Store schema v8]:** On first open, `harness-runtime` migrates `state/runtime.db` from schema `v1`–`v7` to `v8` (the `record_collection` index and an audit record) and refuses, without writing, to open a database of a newer version. (#1363)
    - **[Task map from seeds]:** The Repo Map task map holds only the seeds and the files reachable from them; the other files get the reason `unreachable` and no longer take the map budget. (#1425)
    - **[Starting-file ceiling]:** `context_package_policy.max_starting_files` defaults to 30 and works as a ceiling: the package takes the task files in brief order, then the standard files, and records the cut-off paths in `map_selection.seeds_truncated`. (#1425)

    **Fixed**

    - **[harness-runtime CLI messages]:** An `ensure` timeout, a foreign `[lease_held]` and `repair-import-approval` print exact `ERROR:` and `REMEDY:` lines; a busy SQLite stays `StoreBusy`, and corrupted JSON in the database is an error instead of being skipped. (#1362, #1363, #1365)
    - **[QA logs and records]:** `ops::logs` writes large and binary logs straight to a file without exhausting memory, a failed result write marks the run as not passed, and run recovery no longer hides corrupted JSON. (#1359, #1366)
    - **[Supervisor stop]:** A failed process-group liveness check no longer moves a launch to `Exited`, a stop on Windows keeps the exit code, a worker panic releases the watch, and `i64::MAX` limits saturate instead of overflowing. (#1366)
    - **[ADR precedent as a card]:** A matched ADR precedent stays a card: the package neither embeds nor charges the full ADR text, and an ADR outside the task map still takes part in precedent selection. (#1421)
    - **[Repo Map exclusion reasons]:** Repo Map names why a file is not in the task map: the token budget ran out or no path leads from the seeds, so Context Package no longer blames the budget for files the graph does not reach. The console shows the Repo Map's own tokens and the `symbol_graph` size as two scales against their limits, and the count of each reason even when the file list is truncated. (#1424)
    - **[Claude worker command ceiling]:** The headless Claude worker gets its Bash foreground command ceiling from `execution_policy.qa_command_timeout_seconds` (3600 s by default) instead of the 600 s default, and the prompt names the allowed timeout. `make verify` and other checks longer than 10 minutes no longer end with exit 143 in the `verification` worker. (#1427)
    - **[Repeated narrowed-retry stop]:** `batch auto-decide` no longer loops narrowed-retry: when the report of a repeated narrowed-retry on the same candidate repeats the open items and evidence of the previous one, the policy records a `budget-exhausted`/`narrowed-retry-repeated` stop with a remedy for a human. (#1434)
    - **[Pinned cargo toolchain]:** A verification plan `cargo test` runs the toolchain the workspace pins in `rust-toolchain.toml` or `rust-toolchain` through `cargo +<channel>`, so a check from the repository root no longer fails with `requires rustc <version>` on a machine with another default toolchain. (#1437)
    - **[Non-converging review stop]:** `batch auto-decide` no longer spends the whole developer-retry budget on a code-review → fix-forward loop where each review finds a new defect: after two policy code-review retries in a row, a third report with findings stops the batch as `budget-exhausted`/`review-retry-repeated` with the findings history. A human rewinds the batch to the architect with `batch rewind --to architect`, accepts the residual risk with `override-warning`, or allows one more fix-forward. (#1438)
    - **[Late review findings stop]:** `batch auto-decide` no longer spends a developer-retry on a delta-review finding in code the fix did not change: when every finding above the threshold points at a `path:line` outside the delta lines, the policy records a `no-automatic-route`/`review-late-findings` stop, and a human decides whether to fix them, accept the risk, or return to the architect. (#1438)
    - **[next_action in risk assess]:** `risk assess` output names the batch's final `next_action`. The session no longer takes `review_required: true` as a review requirement and does not run an extra code-review after a rebase when the accepted review of the source candidate already covers the moved one. (#1438)
    - **[harness-runtime build hint]:** The `runtime-autostart-failed` warning about an unbuilt or stale `harness-runtime` suggests `cd native/harness-runtime && cargo build --release`: a build from the workspace directory takes the toolchain from its `rust-toolchain.toml` and does not fail with `requires rustc` on a machine with another default toolchain. (#1441)
    - **[Finding-free review stop]:** `batch auto-decide` no longer sends a finding-free code-review report into a budgeted developer-retry when its only obstacle is a failed check: the policy records a `no-automatic-route`/`unknown-reason` stop with `sign: read-only-check`, and a human decides whether to fix the environment or name the diff defect. (#1437)

    **Security**

    - **[Worktree symlink escape]:** `worktree.create` and worktree seeding no longer write outside the repository through symbolic links, and an I/O error other than a missing file is a refusal instead of being skipped. (#1361, #1439)
    - **[QA container plan]:** The container plan rejects `HTTPS_PROXY`, `HOME` and `A=B`-style entries in `plan.environment`, the `egress-net` stage, flag-like arguments in images and ids, and relative or non-normalized paths in `policy`. (#1359, #1366)
    - **[Secrets and the QA directory]:** An unfinished launch redacts secrets atomically, overlapping ones included, and a `qa.run` whose run directory lies inside the state directory is refused with `PolicyDenied` without writing. (#1366)
    - **[IPC server hardening]:** The server does not allocate memory for an announced frame that never arrives, drops a stuck reader on the write timeout, survives a connection-limit overflow, and keeps the token out of debug output. (#1359, #1362)
    - **[state path checks]:** Export, rollback and QA evidence writes reject `../`, absolute and `.` paths; the snapshot count stays within its limit under concurrent writes, and a pathological `fnmatch` pattern no longer slows the check down. (#1363)
    - **[Windows FFI soundness]:** `platform-ffi` removes aliasing UB in `Overlapped`, no longer takes exit code `259` of a finished process for a live process, checks the thread's PID on resume, and checks for overflow before allocating in `Job::processes`. (#1360)

## v2.2.2 — 15 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 3 · Changed: 6 · Fixed: 7 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.2.2">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: bugfix and wave-1 architecture release for context budgeting, orchestration, Gemini CLI, QA, and the web console. Recalibrated the `utf8-ascii-split-v3` token estimator (eliminating ~30× overestimation on Cyrillic text), bounded ADR precedent cards and disabled them when ADR memory is active, aligned effective role `context_limit` with explicit `max_tokens`, added early `review-deferred-evidence` pauses and `auto_retry_min_severity` filtering for carried review findings, defaulted Gemini ACP to `--sandbox=false` with timeout stderr diagnostics, added `qa log` and structured QA retry handoffs, replaced external `kill` calls in Rust test fixtures with `nix::sys::signal`, decomposed CLI/health/hooks/adapters, and migrated console jobs to async subprocesses with a bulkhead pool.</p>

??? note "Full notes"

    **Added**

    - **[CLI QA log reader]:** Added `coordinator.py qa log --dispatch <id> [--tail N]` reading `qa-artifacts/*.log` in both file-ledger and `harness-runtime` store epochs. (#1481)
    - **[ADR precedent card policy limits]:** Added `max_precedent_cards` (5, `>= 0`) and `precedent_cards_max_tokens` (10000, `>= 0`) to `context_package_policy`, plus FMEA `context-package-precedent-cards-unbounded`. (#1473, #1477, #1478)
    - **[Environment-deferred review criteria and early pause]:** Added optional `unverified_reason` (`environment` | `evidence-missing`) to `review.spec.criteria` and an early `no-automatic-route: review-deferred-evidence` pause (FMEA `review-unverifiable-criterion-developer-retry`) before spending a `developer-retry`. (#1479)

    **Changed**

    - **[Recalibrated `utf8-ascii-split-v3` token estimator]:** Updated `harness/token_estimator.py` coefficients to `0.365` / `0.450` tokens per UTF-8 byte instead of `7.008078` for non-ASCII bytes. (#1487)
    - **[Effective role budget follows explicit `max_tokens`]:** Explicitly raising `max_tokens` above `context_limit` within window headroom automatically raises the effective `context_limit` with a config-load warning; admission refusal reports both ceilings and FMEA `context-package-exceeds-role-budget`. (#1486)
    - **[Carried review findings filtered by threshold]:** `carried_items._review_findings` carries only findings at or above `auto_retry_min_severity` into `developer-retry`. (#1479)
    - **[CLI, health, hooks, MCP, and shared adapter decomposition]:** Extracted `worker_common.py`, `adapters/base.py`, `git_worktrees.py`, `seed_install.py`, `checks/test_author.py`, `hooks/shell_parser.py`, and `orchestration/queries.py`; cleaned up `delivery_stats`, `memory`, and `gate_runner` (bounded QA command timeouts with `partial_result`, `LC_ALL=C`). (#1492, #1495, #1498)
    - **[Async console subprocesses and bulkhead pool]:** Migrated console command execution to `asyncio.create_subprocess_exec`, isolated slow operations in `BlockingPool`, and offloaded `JobService` journal writes off the event loop with atomic phase/slot/cache finalization. (#1501)
    - **[Test helper deduplication]:** Consolidated shared test fixtures and helpers into `_support`/`_helpers` modules and `tests/web/fake-socket.ts` without coverage loss. (#1503)

    **Fixed**

    - **[Strict ADR memory contract and FMEA propagation]:** Disabled heuristic `precedent_cards` whenever ADR project memory is active outside `--no-memory`, and preserved `exc.fmea` when wrapping `ContextPackageError` into `CoordinatorError`. (#1473, #1478)
    - **[Gemini ACP startup timeout and stderr diagnostics]:** `gemini_worker.py` passes `--sandbox=false` by default and reports `stderr` tail, `REMEDY:`, and FMEA `gemini-acp-startup-timeout`. (#1480)
    - **[Developer retry handoff after QA failure]:** Carried `failed_checks`, `blockers_details`, and `artifact` into non-review retry handoffs, and improved `concise_evidence(..., failed=True)` to surface failing tests and panics. (#1481)
    - **[Gemini `test_author` health and test race]:** Routed Gemini `test_author` health checks through the Python adapter and eliminated a race condition in the Gemini worker SIGTERM test and ACP traces. (#1469, #1470)
    - **[Rust test cleanup without external `kill`]:** Switched `supervisor` and `harness-runtime` test `Drop` fixtures from `Command::new("kill")` to `nix::sys::signal` (`killpg`/`kill`). (#1484)
    - **[Hook, script, packaging, and Windows hardening]:** Closed shell-parser and `project.json` validation gaps, fixed cross-platform `bash` resolution on Windows, and added `git_worktrees.py` to `engineering-suite` resources (`CAPABILITIES.json`). (#1492, #1495)
    - **[Follow-up batch verification route with empty risk diff]:** `_continues_a_candidate()` now checks `rebase.batch_base()`, `assess_risk()` reports FMEA `verification-route-empty-risk-diff` with `batch create --supersedes` recovery, and out-of-band commit verification is documented in `integration-route.md`. (#1505)

## v2.2.1 — 14 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 7 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.2.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: full Google Gemini CLI support as a third runtime alongside Claude Code and Codex. Includes the ACP external worker adapter and observable orchestration adapter, native hooks via `.gemini/settings.json`, protected `test-author`, session token and cost tracking in `delivery-stats`, the Gemini provider in the web console advisor, sandbox health checks, `GEMINI.md`, and `--runtime gemini` in the global installer.</p>

??? note "Full notes"

    **Added**

    - **[External Gemini CLI worker (ACP)]:** Added the standalone `harness/adapters/gemini_worker.py` adapter to run workers in Google Gemini CLI over ACP with model, `cwd`, native write probe, permission filtering, and tool policy enforcement, plus `runtime: "gemini"` support in `.harness/orchestration.json` schema and health checks. (#1444, #1446)
    - **[Gemini CLI hook drivers]:** Extracted the `RuntimeHookDriver` contract (`harness/project/hooks/hook_drivers.py`), updated the `hook_response.py` envelope, and added `gemini-settings.json.tmpl` to wire managed hooks into `.gemini/settings.json` with `harness health` checks. (#1444, #1447)
    - **[Protected Gemini CLI test-author]:** Added the isolated `harness/health/gemini_test_author.py` adapter and `test_author.runtime: "gemini"` support with a read-only policy, pre-write patch validation, and execution through `isolated_runner`. (#1444, #1448)
    - **[Gemini delivery stats and cost]:** Added Gemini session parsing (`--gemini-sessions`) to `delivery_stats`, generalized `estimate_cost()` with example rates in `rates.example.json`, and updated terminal and HTML reports. (#1444, #1449)
    - **[Configuration advisor and Gemini environment checks]:** Added the `gemini` provider to the web console AI advisor and added `environment.gemini_sandbox` and `environment.gemini_uv_cache` checks to `harness health`. (#1444, #1450)
    - **[Observable Gemini ACP adapter]:** Added `harness/orchestration/adapters/gemini.py` for streaming step and event observation of Gemini CLI orchestration sessions. (#1444, #1451)
    - **[Packager, GEMINI.md, and global installer]:** Added `NativeAdapter("gemini")` for `harness context-budget`, the `GEMINI.md` seed file, `.gemini/skills` profile handling, and `--runtime gemini` in `bin/install-global.py`. (#1444, #1452)

## v2.2.0 — 9 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 10 · Changed: 3 · Fixed: 6 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.2.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: web console v4. All 13 sections moved to the new design with a floating sidebar, a `⌘K` palette and light and dark themes. The screens got new server data: the dispatch brief in reports, the FMEA trigger feed, commit checks, the general Repo Map and capability contents. Console snapshots build faster, and the runtime store reads collections in pages and no longer meets the frame limit.</p>

??? note "Full notes"

    **Added**

    - **[Web console v4 design]:** All 13 sections of the web console moved to the new design: a floating collapsible sidebar, a `⌘K` palette to jump between sections, light and dark themes and shared pill tabs. Every screen shows real console-server data instead of placeholders. (#1417)
    - **[Dispatch brief in reports]:** The dispatch card on the Reports and publishing screen shows its brief: role, purpose, definition of done, write and review scopes, constraints, verification commands and gates. The server returns only the listed fields and masks secrets in the text. (#1417)
    - **[FMEA trigger feed]:** Hooks and CLI commands write FMEA triggers to `.harness/.sandboxes/logs/fmea-triggers.jsonl`, and the FMEA screen shows the recovery-attempt feed. An error without `FMEA:` appears in the feed as a stop that leads to RCA. (#1417)
    - **[Commit checks]:** Agent activity shows the passed checks of every commit: tests before the commit, no assistant attribution and a branch that matches `branch_pattern`. (#1417)
    - **[Role commit counter]:** A session row in Agent activity shows the number of the role's commits on the branch at once, without opening the Commits tab. (#1417)
    - **[General Repo Map]:** Repo Map builds a general map without seeds and shows edge confidence and the files excluded by the budget. The Context Package has schema v5 with the `map_selection` and `ambiguous_references` fields. (#1417)
    - **[Capability contents in Project]:** The Project screen shows the number of files, skills and hooks of every capability, counted from the install plan. (#1417)
    - **[Skill profile writes]:** The Skill profiles tab in Settings applies changes with the `configuration-skill-profiles` command: it checks the file digest, validates the document and writes `.harness/skill-profiles.json` atomically. (#1417)
    - **[Paged store reads]:** The runtime store `state.read` request has an optional `page` field (protocol 1.10, ADR 0049): the `audit` collection is read in pages and no longer meets the 15 MiB frame limit. A client reads the whole collection as before when the runtime is older than 1.10. Restart `harness-runtime` to remove the limit risk. (#1417)
    - **[Loading indicator]:** While a console section waits for its data, it shows a hopping mini mascot with a caption that names what is loading, so loading no longer looks like "no data" or "No sessions yet". Under `prefers-reduced-motion` the mascot stands still; the console mascot no longer has a floor shadow. (#1419)

    **Changed**

    - **[Faster console snapshots]:** The `recovery.view`, `harness.maintenance` and Home snapshots build faster: `recovery status` is about six times faster and parallel tree walks share one result. The limit of unfinished requests per connection grew from 4 to 8, so pages with several snapshots no longer get `busy`. (#1417)
    - **[Batches read through plans]:** Runtime store readers take batches by plans and paths instead of reading the whole collection. Coordinator commands and console screens keep working when `batches`, `dispatches` and `context-packages` outgrow the frame limit. (#1417)
    - **[Task titles in Repo Map]:** The task picker in Repo Map shows the ticket title, and the coverage and symbol kinds of a stale map are counted from that map with its commit marked. (#1417)

    **Fixed**

    - **[Decisions snapshot]:** Home and the decisions section read reports and dispatches from the runtime store by path, so the decisions snapshot no longer fails with `malformed_request` on a large store. (#1417)
    - **[Names on Home]:** Topology nodes and health links on Home take their accessible name from the visible text and pass the axe check. (#1417)
    - **[Label and update tests]:** The test of English labels of reports and orchestration reads the sources of the new design, and the test of a refused `harness update` does not count runtime state as a harness file. (#1417)
    - **[Commits switch]:** The "Whole batch / role" switch on the Commits tab of Agent activity sits in the branch row again and no longer stretches into a pale strip over the header and the commit rows. (#1419)
    - **[Minor console defects]:** On the Timeline a short finished step no longer covers the start of the active bar's label, the Step age and Load and Retry rows on Statistics start at the top of their cards, and the role caption in Skill profiles wraps instead of cutting off the token estimate. (#1419)
    - **[Flaky tests]:** Two tests that failed at random without a code change and turned CI red are removed: the ledger cache release in console snapshots and the `dispatch wait` poll with heartbeats. (#1419)

## v2.1.5 — 8 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 6 · Changed: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.1.5">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: choosing the skills for each role. A project sets in `.harness/skill-profiles.json` which skills each role sees: an external Claude Code or Codex worker gets only the skills of its role's profile pinned in the brief, and the main checkout and a user worktree get the `interactive` profile; `harness context-budget` and `harness health` estimate the startup context against a budget, and the token estimator is calibrated on Codex and Claude Code measurements.</p>

??? note "Full notes"

    **Added**

    - **[Building skill profiles]:** `harness init`, `adopt` and `update` build the profiles from `.harness/skill-profiles.json` into `.harness/skill-profiles/<profile>/` directories with links to the skills and their own `REGISTRY.md`, write `.harness/skill-profiles.lock.json` and point `.claude/skills` and `.agents/skills` at the `interactive` profile, so the runtime in the main checkout sees only the selected set. `files.skill_profiles` in `harness health` reports drift of the profile directories, `harness health --fix` rebuilds them with the same function, and `harness uninstall` removes the directories, the resolved file and the schema. Without a profiles file the links point at the whole `.harness/skills/`, as before. (#1315)
    - **[Skill profile in the brief]:** `dispatch create` pins the role's skill profile snapshot `skill_profile` and `skill_profile_sha256` from `.harness/skill-profiles.lock.json` in the brief, the approval is bound to the digest, and the supervisor refuses to start when the snapshot does not match the digest. Changing the profiles after approval does not change a running dispatch, a restart keeps the pinned digest, and a brief without these fields starts as before. A stale resolved file stops `dispatch create` until `harness health --fix`. (#1316)
    - **[Skill profile in a worktree]:** the `harness worktree-skills <repo> <worktree>` command points the `.claude/skills` and `.agents/skills` links of a registered user worktree at the `interactive` profile of the main checkout and sets `skip-worktree` on tracked links, so the worktree's `git status` stays clean and a repeated run changes nothing. `--clear` restores the original link targets and index flags; without `interactive` the command only reports it and exits with code 0. (#1320)
    - **[Startup context budget]:** the `harness context-budget <repo> [--json]` command estimates the Claude Code and Codex startup context from project sources for the full skill set and for each profile from `.harness/skill-profiles.json`, with the estimator version, the share of the window and an "outside the project" line that is not part of the total; MCP is not measured. The `files.context_budget` check in `harness health` compares the totals with `budget.total_tokens` and `budget.profiles` and, when they are exceeded, gives `warn` with the three largest sources, and `files.skill_profiles` warns that profile isolation is not guaranteed for Claude Code. The command writes nothing; without a budget the check stays `ok`. (#1318)
    - **[Subagent skill profile]:** the skill discovery page and the `/implement` reference on the Claude Code runtime describe that in Claude Code a subagent and a role with `transport: in-process` see the parent session's skill set, not the role's profile from `.harness/skill-profiles.json`. A role profile is meant only for an external worker with `transport: external`. (#1317)
    - **[External worker profile]:** an external Claude Code and Codex worker sees only the skills of its role's profile: the adapter checks the skills' SHA-256 against the brief snapshot and, while the worker runs, switches the `.claude/skills` and `.agents/skills` links of the issue worktree with the `skip-worktree` flag, and after the worker exits or stops, after `dispatch cancel` or recovery the links return. `dispatch publish` refuses when a batch commit changes these links; a worker with the rebase goal and the container executor run without a profile. (#1319)

    **Changed**

    - **[Measured token estimator]:** the token estimate for the Context Package, Repo Map, memory and the developer retry start counts ASCII and non-ASCII UTF-8 bytes with different coefficients from Codex and Claude Code measurements (ADR 0044), so English text is estimated lower and Russian text noticeably higher than before. A new Context Package records `schema_version` 4 and `token_estimator_version`, a package of the previous version is read as `utf8-bytes-per-2-v1` and is not reused for new dispatches, and running dispatches keep their pinned `context_budget`. (#1314)

## v2.1.4 — 4 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 5 · Changed: 11 · Fixed: 7 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.1.4">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: closed batches can be marked for deletion and deleted (`batch mark-delete`, `batch purge`, background deletion in `harness-runtime serve` and the trash in "Work progress"), the console's "Work progress", "Orchestration" and "Container run" became more compact, and commands that write a dispatch status no longer fail with `AnswerTooLarge` on a long batch history.</p>

??? note "Full notes"

    **Added**

    - **[Background batch deletion]:** A running `harness-runtime serve` deletes every batch in the `deleting` state from the runtime store once a minute, as `batch purge` does. If a batch cannot be deleted (for example, its run is still working), the reason is written once to the `serve` log, the batch stays in `deleting`, and the others are deleted. If no batch is marked, the runtime writes nothing. (#1356)
    - **[Trash in "Work progress"]:** In the web console and the TUI, a task, batch and dispatch in "Work progress" have a trash icon. It is active only for a closed batch (`completed`, `not-required` or `abandoned`), and for a task only if it has at least one such batch. The confirmation shows which batches and dispatches will be marked and requires the approver's name and a reason. The console server then runs the catalog target `batch-mark-delete` with the chosen selector (`--ticket`, `--batch` or `--dispatch`), and the coordinator checks the batch state again. A dispatch in `deleting` disappears from the session list, and a batch in `deleting` gets the "Deleting" label. (#1355)
    - **[Deleting closed batches]:** The new `batch purge` command deletes a batch in the `deleting` state from the runtime store together with its plan, dispatches, statuses and finished runs in one request and records every deleted row in the audit; reports, QA artifacts and the audit log stay. Without `--batch` the command processes every batch in `deleting`, and a batch whose run may still be working goes to `refused` with a reason and stays in `deleting`. In the web console and the TUI this is the `batch-purge` target with a confirmation, and in the file-ledger epoch the command refuses. (#1353)
    - **[Marking a batch for deletion]:** The new `batch mark-delete` command moves a closed batch (`completed`, `not-required` or `abandoned`) and the live statuses of its dispatches to the `deleting` state; the batch is selected by `--batch`, `--ticket`, `--integration-ref` or `--dispatch`. A human approves the mark (`--approved-by`, `--approved-at`, `--reason`), or the `policy:after-merge` policy does when the commit from `--merge-commit` is already in `origin/<base_branch>` of the local git. An open batch is first closed with `batch abandon`, and in the file-ledger epoch the command refuses. (#1352)
    - **[Marking batches after merge]:** If the project has the `backend-orchestration` opt-in, `/to-pull-requests` marks the ticket's batches for deletion with `batch mark-delete --ticket "#<ID>" --after-merge --merge-commit <sha>` after a verified merge of the PR of a ticket without an epic into `base_branch`. In `--release` mode, after the release merges into `base_branch` and the epic closes, the agent waits until the developer runs `/delivery-stats <epic>` or declines it, then marks the epic's batches through `--integration-ref` and lists the skipped open batches. A release into another `integration/*` branch, a `pipeline::fast` ticket and a project without the opt-in mark nothing. (#1354)

    **Changed**

    - **[Compact "Work progress"]:** In the TUI and the web console a session group takes one line "task · batch · creation date", and a session takes one line with a status icon, role, dispatch and a date without the year: the start for a working session, the end for a finished one. The web console shows all sessions without the five-row limit, keeps their list on the left at the full window height, and shows the route, events and steps on the right, one under another. (#1388)
    - **[Session tabs in the web console]:** To the right of the session list the web console shows the route diagram and tabs, as in the TUI: "Session" shows the AI dialogue as a chat, "Events" shows one line per step with a kind icon, a filter and a legend, and "Batch timeline", "Execution" and "Access" show the timeline, the runtime observation and the launch facts with environment checks. Steps are read from the worker log of any session, including a finished one, so the old empty "Steps and events" list is gone. (#1388)
    - **["Work progress" layout]:** The web console page fits the window without scrolling: the session list and the open tab scroll inside their blocks, and the route and the session tabs share one panel. The counter tiles are gone, the step sources became two lines next to the buttons, and the trash appears on hover, focus or row selection. (#1388)
    - **[Session route as a pipeline]:** When a session is selected, the web console fills the passed route links one after another and highlights the reached steps, and a working step has a flow on its incoming link and a running bar under it. A finished route then stays still, and with reduced motion enabled in the system there is no animation. (#1388)
    - **[Console in the session tabs]:** "Session", "Events" and "Batch timeline" look like a console: "Session" has monospace lines without bubbles, a series of messages under one square role mark and a tool call on one line with an icon. "Events" and "Batch timeline" became a feed, as in "Reports": the event number or time, kind and tool or role stand above the event text, and a tool call is shown together with its result. The event kind icon sits on the feed line, and the "Events" filter and counter stand to the right of the session tabs. The "Pending decisions" panel on this page is hidden when there are no decisions or they could not be read. A long session list scrolls inside its panel and no longer stretches the window. (#1388)
    - **["Task board" counters]:** Four counter tiles were replaced by a line of facts above the search, so the board columns fit a 1366×768 window without page scrolling. (#1388)
    - **[Container run page]:** The six route stages became one step bar instead of a list and a second row of tabs: a step has a number, a title and its state in words, and the color repeats the state. A long blocking reason wraps by words and stays inside the edge, the context and the environment facts stand as lines under the title, and the selection fields form one compact row. (#1388)
    - **["Orchestration" summary]:** In the web console "All tickets", the new "Batch" table and Dispatch became tabs of one panel with one scroll, "All tickets" opens first, and the dispatch filters and the selection size stand to the right of the tabs. The "Batch" table shows the batch duration and its dispatches as role icons in launch order; the "Pipeline" diagram on the "Flow" tab and the "Timeline" in "Work progress" got a task filter, the batch history on the Runtime tab scrolls inside and is no taller than the neighbouring timeline, the hints of the "Flow", "Quality", Runtime and "Decisions" tabs (for example, "heartbeat · lease · recovery") moved into the header line instead of a separate line, and its figures became a line of facts like other blocks; the "Pending decisions" card on the "Decisions" tab looks like the neighbouring charts and names the reason in words, for example "Runtime is not running", not only by the `runtime_unavailable` code; the figures under the tiles are separated by dots, batch cards lost the colored stripe except a batch that needs attention, and age and time in the tickets table stay on one line. In the TUI the ledger lock and the statistics became a line and aligned pairs without a separate card, the batch history is one line per batch, and the coordinator commands moved to a separate "Commands" screen next to the "Recovery" and "Container route" buttons. (#1388)
    - **[Console color and labels]:** In the web console and the TUI color stays only on signals: "Task board" chips are neutral except open blockers, "Needs attention" and the "Recovery" note have a plain border instead of a colored stripe on the left, and the constant "Context" values on Home are no longer green. Selects in panel heads and filter rows match the height of the neighbouring buttons, the Home links lost the "→" arrows, badges are no longer italic, "Help" is not set in capitals, and in the TUI the "Orchestration" subtitle stands on its own line under the title and is not cut, and loading is shown on one line. (#1388)
    - **["Work progress" in the TUI]:** The chat shows model messages without markdown markup: bold text is highlighted, code is colored, and a list item starts with "•". Panel headings use sentence case, and the pulsing dot next to the status shows only for a working session. (#1388)
    - **[Session list in the TUI]:** A session in the TUI always takes one line with aligned role, dispatch and date columns, and a separator stands only between batch groups, so a narrow list no longer wraps the date onto a second line. (#1388)

    **Fixed**

    - **["Task board" card in the TUI]:** The "Card" panel is visible again next to the task list, and the "No blockers" checkbox shows its label instead of an empty field. (#1388)
    - **["Awaiting decision" in the web console]:** Only a session of an open batch gets the "Awaiting decision" status, so sessions of finished and deleting batches no longer fall into this counter and filter. (#1388)
    - **[Duration of a finished session]:** For a finished dispatch the TUI and the web console show how long it ran instead of the age and "silence" that kept growing after it ended. (#1388)
    - **["Work progress" path in the TUI]:** "Work progress" opened from Home shows the path "Home › Work progress" without a batch; a batch appears in the path only on the screen that Orchestration opened for that batch, and there the list keeps only its sessions. The batch in the path is no longer a link, because it opened the timeline of another batch. (#1388)
    - **[Session on entering "Work progress"]:** The TUI opens "Work progress" on the session that is working now in an open batch, and without one on the first session of the list, so an approved but not started dispatch or a stale status of a closed batch no longer takes over the screen. (#1388)
    - **[Coordinator outside the main checkout]:** `coordinator.py` refuses with the FMEA record `coordinator-repo-is-linked-worktree` when `--repo` points to an issue worktree, and no longer reads the empty worktree state instead of the project ledger. From the worktree creation step on, `/implement` requires reading it only by absolute paths, without `cd`. (#1387)
    - **[Long batch history]:** `dispatch create`, `dispatch heartbeat`, `batch abandon` and other commands that write a dispatch status or close a batch no longer fail with `AnswerTooLarge` in a store with a long batch history. The `/implement` pipeline again creates dispatches and brings a batch to a final state. (#1380)

## v2.1.3 — 3 December 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 1 · Changed: 1 · Fixed: 3 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.1.3">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: a batch no longer closes with a live dispatch or revives a dispatch after closing, `batch auto-decide` continues after a developer blocker with `scope_extension`, and the console shows batch progress by role and groups "Work progress" by task.</p>

??? note "Full notes"

    **Added**

    - **[Batch progress by role]:** `batch list` returns a `progress` field for each batch: the pipeline roles in order, with the status and attempt count of each. So the Orchestration tab of the TUI and the web console shows every batch, not only the last three, and draws a progress bar for each. Selecting a batch opens "Work progress" for its dispatches only: in the web console this is `agent-activity?batch=<id>`, in the TUI it is Enter; the batch timeline in the TUI now opens with the `t` key. (#1351)

    **Changed**

    - **["Work progress" by task]:** The web console and the TUI group "Work progress" sessions by task. Tasks go by descending ticket number, batches of one task from newest to oldest, and dispatches inside a batch in pipeline order. The `steps.subscribe` roster got the `batch_created_at` field. A dispatch of a closed batch takes its state from the batch record, so a stale `dispatch-status` record no longer shows it as running. (#1349)

    **Fixed**

    - **[Closing a batch with a live dispatch]:** The runtime store and the coordinator refuse to close a batch while one of its dispatches keeps a live status (`approved`, `working` and other open ones); the refusal names those dispatches. `batch abandon` and `batch not-required` now close live statuses themselves, even when the batch record already considers the dispatch closed, and `ledger validate` shows existing inconsistencies in the `warnings` field and keeps the ledger valid. (#1350)
    - **[Reviving a dispatch of a closed batch]:** The runtime store and the coordinator no longer move the `dispatch_status` of a dispatch of a closed batch back to a live state, for example when a QA run without a report returns the dispatch to `approved`: the refusal names the batch and its state and writes nothing. A move to `blocked`, `failed` or a closed state still passes, and a new batch continues the work of a closed one. (#1370)
    - **[Developer blocker with scope_extension]:** `batch auto-decide` no longer stops the batch with `no-automatic-route`/`unknown-reason` when the developer returned `outcome: blocked` and requested the missing path in `scope_extension`. The `auto` policy appends the path when it stays inside the role's write ceiling and routes a developer retry with the `requirements` reason. Such a retry spends an attempt from `retry_policy.max_developer_retries`, so repeated requests do not loop the batch. (#1377)

## v2.1.2 — 3 December 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.1.2">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: `batch auto-decide` applies the architect's `scope_extension` before the `commit-plan` gate, and the coordinator reads non-ASCII file names.</p>

??? note "Full notes"

    **Fixed**

    - **[Scope extension in auto-decide]:** A standalone `batch auto-decide` no longer stops the batch at the `commit-plan` gate when the architect requested a `scope_extension` inside the writer's write ceiling: the policy judges the report on the scope with the extension, appends the extension and accepts the report, as the `report submit` chain does. Before, such a report, for example one with `risks.status: present`, needed a manual `batch extend-scope` and `batch resume-stop`. (#1345)
    - **[Non-ASCII file names]:** The coordinator no longer treats a file with Cyrillic or other non-ASCII characters in its name as outside the batch scope: changed file names are read without git quoting, so `auto-decide` no longer routes a clean report to a developer retry. (#1368)

## v2.1.1 — 2 December 2026 {.ah-release-title}

<p class="ah-release-meta">Changed: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.1.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: a cause tree in the RCA phase and the full RCA in the bug-ticket body.</p>

??? note "Full notes"

    **Changed**

    - **[RCA cause tree]:** The RCA phase of `diagnosing-bugs` builds a cause tree instead of a why-chain: every candidate cause is `confirmed` or `refuted` with evidence, or `open` with the next check, so the reader sees what was checked and what is left. The bug-ticket body now holds the full RCA (reproduction, cause tree, evidence, fix direction and FMEA entry) instead of a short summary. (#1371)

## v2.1.0 — 30 November 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 11 · Changed: 6 · Fixed: 10 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.1.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: an FMEA catalog with recovery scenarios · a stop rule with two attempts and an RCA ticket · PR labels and the epic integration PR · scope extension inside a batch · a batch returns to auto after a human clears its stop.</p>

??? note "Full notes"

    **Added**

    - **[Integration PR mode]:** `/to-pull-requests --release <epic>` opens the PR of the epic's integration branch labelled `pr::integration` into `base_branch` or, with `--target <branch>`, into another `integration/*` branch, and calls the Release Gate in an opt-in project. After a confirmed merge into `base_branch` the epic is closed with `status::done`, and the integration branch stays until the developer decides its fate. (#1027)
    - **[PR and RCA labels]:** The label vocabulary gained the `pr::*` axis (`pr::ticket` for a single-ticket PR, `pr::integration` for a PR from an `integration/*` branch), the context label `rca::done` for a bug ticket from a finished RCA, and the terminal status `status::done`; `harness health` treats them as canonical. An existing project gets the labels by running `/setup-labels` again after `harness update`; old PRs and tickets are not relabelled. (#1024)
    - **[Ticket PR labels]:** `/to-pull-requests` opens a ticket PR with the `pr::ticket` label and the ticket's single `type::*` label, and the `/to-guide` guide points to this command. The labels tell a ticket PR from an integration PR and filter it by type; if the ticket has no `type::*` or several, the agent asks for the type instead of guessing it from the title or the diff. (#1025)
    - **[RCA phase]:** `diagnosing-bugs` gained an RCA phase at a stop: up to five evidence-backed "why" steps, a root-cause class and an RCA draft in `docs/tasks/` with a proposed FMEA entry, plus a `type::bug` + `rca::done` ticket draft when the root cause is in the harness. The agent looks for a duplicate among open `type::bug` tickets and writes to the tracker only after the developer's explicit "yes". (#1028)
    - **[FMEA catalog]:** Failure modes with a verified recovery scenario are collected in `harness/fmea/catalog.toml`: each entry has a permanent GUID, a detection, a "do X and retry" scenario and a recovery test. `python scripts/fmea_catalog.py new <title>` creates an entry, and `scripts/verify.py` fails when the code drifts from the catalog. (#1032)
    - **[Errors with an FMEA line]:** `HarnessError` takes `fmea` instead of `remedy`: the remedy text comes from the catalog, and the CLI prints the line `FMEA: <guid> (<title>)`. The first entry, `git-timeout`, covers a hung Git in the Context Package builder and is checked by a recovery test. (#1033)
    - **[`harness fmea show` command]:** `python scripts/fmea_catalog.py db` builds the SQLite file `.harness/fmea.db` from the catalog, and `harness fmea show <title|id>` prints an entry by `title` or GUID. The file is not committed and takes no part in error handling. (#1034)
    - **[Stop rule]:** `/implement` and `/fast-implement` apply the recovery scenario of an error with an `FMEA:` line and treat a remedy without it as a hint. If the work does not come back, the agent runs the RCA phase, leaves the stopped work as is and takes the next free ticket of the epic; the two-attempt rule sets the number of attempts and the human call (#1327). (#1035)
    - **[RCA epic documentation]:** The documentation explains PR labels, the RCA phase, the stop rule and the FMEA catalog: new pages "FMEA catalog" and "Stop and RCA", skill pages describe the new behaviour, and the label and CLI references cover the `pr::*` axis, `rca::done` and `harness fmea show`. (#1031)
    - **[Batch scope extension]:** A writer or architect that needs a path outside `allowed_paths` requests it with the report field `scope_extension` (`paths` and `reason`), and the batch appends the approved extension to the same `batch_id` instead of abandon and `--supersedes`: under `approval_policy: auto` the policy appends it within the writer's write ceiling, under other policies `batch extend-scope` does it with human approval. Extensions are stored append-only in `scope_extensions`, the next dispatch gets the plan plus the extensions, `batch preflight` names out-of-scope tests in advance in `scope_hints`, and scope refusals carry FMEA catalog entries. (#1330)
    - **[FMEA for a glued command]:** `test_summary.py` recognises a usage error of the command it runs (an argparse `usage:` block and a `<tool>: error:` line), most often caused by two commands glued into one line, and prints `Usage error:`, `FMEA:` and `Remedy:` after the summary: the agent splits the commands and repeats the check instead of looking for the cause in the code. (#1327)

    **Changed**

    - **[Significant failures in FMEA]:** The FMEA catalog grew from 14 to 54 entries based on actual failures from session logs and batch stops: environment (Git, memory, delivery reports, Context Package, Repo Map, parsers, QA, runtime cutover), the role report contract (`report-schema-invalid`, `report-checks-not-approved`, `report-commit-map-incomplete`, `report-changed-files-mismatch`), dispatch send, integration record, QA evidence, ledger lock, Git remote, a stale snapshot and the worktree session. About 90 call sites pass `fmea=FmeaId.X`, and their `remedy` comes from the catalog. Hooks gained three new reasons with FMEA: `public-metadata-file-unreadable` (`block-public-attribution`), `direct-commit-unresolved` (`block-direct-master`) and `branch-force-delete` (`block-dangerous-git`). (#1326)
    - **[Two attempts and an RCA ticket]:** The stop rule of `/implement` and `/fast-implement` is stricter (ADR 0046): an error with an `FMEA:` line gets at most two recovery attempts, and an error without it stops the work at once. At the stop, the RCA phase of `diagnosing-bugs` files a `type::bug` + `rca::done` ticket without confirmation or comments on a duplicate; the ticket link is the human call, and the agent takes the next free ticket of the epic. Sending an unapproved dispatch and `batch create` without the integration tip in its base got the FMEA entries `dispatch-not-sendable` and `batch-base-missing`. (#1327)
    - **[`fmea` field in the hook verdict]:** The managed hook verdict gained an `fmea` field next to `reason_code`. Seven analysed blocks (`branch-name`, `worktree-branch-name`, `scratch-location`, `qa-gate-missing`, `unbounded-check`, `public-attribution`, `direct-commit`) carry the GUID of an FMEA catalog entry, and their `remedy` comes from that entry's `recovery`. Other verdicts carry `fmea: null`, and their reasons are recorded as "no recovery scenario". The messages of these rules start with the prefix `[<reason_code>] `, and `harness update` installs the new module `.claude/hooks/hook_fmea.py`.
    - **[Ticket closure with `status::done`]:** After a confirmed merge of a ticket PR, `/to-pull-requests` checks the merge by the PR state, replaces `status::in-progress` with `status::done`, closes the ticket and moves unblocked dependent tickets to `status::ready`. A ticket is closed right at the merge into `integration/*`, so native `blocked_by` links are released. (#1026)
    - **[Remedy of an internal invariant]:** An internal invariant violation in the Python part of the harness now sends the agent to the RCA phase of the `diagnosing-bugs` skill instead of "file a bug report with this traceback": such a failure has no verified recovery scenario. `invariant_violation` errors of the Rust runtime are unchanged. (#1029)
    - **[Short test author probe]:** `make test-author-probe` runs only the two clean-room scenarios that call real Claude Code (`isolated_test_runner` and `full_route_worktree`), not the whole clean-room. The probe is faster and does not fail on scenarios unrelated to the test author; `make test-clean-room` and `scripts/verify.py` still run every scenario. (#1303)

    **Fixed**

    - **[Batch back to auto]:** `batch resume-stop` and `batch rewind` gained the `--resume-auto` flag: the human who cleared a stop returns the batch to `approval_policy: auto` with one decision, and the policy, not the operator, takes the next decisions again. Without the flag the batch stays under manual approval after recovery, as before; a new pause turns auto off again. (#1332)
    - **[Git in a worktree session]:** The worktree rule requires running git in an isolated worktree session as a plain single command from the worktree directory and opening write access to `.git/worktrees/<name>` before the first commit; the agent no longer wastes steps on "git in a form too complex" and `index.lock: Read-only file system` refusals. The `worktree-not-registered` and `worktree-lost` refusals got FMEA entries with the recovery command in the message. (#1329)
    - **[QA gate by the parsed command]:** The `require-qa-gate` hook decides whether a command creates a PR/MR from the parsed command, not from its text. `grep "gh pr create"`, `rg "glab mr create"`, heredoc data, a commit message and `python -c` code with this text are no longer blocked. `gh pr create`, `glab mr create` and a `glab api` POST to `merge_requests`, including inside `bash -c` and chains, are blocked without a passed `qa-gate` as before; an unparseable command with such text is blocked (fail closed). `harness update` installs the new `qa-gate-state.py` and `pr_commands.py`. (#1321)
    - **[Memory baseline]:** Editing `CONTEXT.md` or an ADR no longer fails `scripts/verify.py` on `test_fts5_baseline_is_reproducible`: the memory evaluation reads the corpus from the pinned snapshot `tests/memory/fixtures/current-corpus.json`, not from the live files. One command, `python scripts/memory_baseline.py refresh`, updates the snapshot and `baseline_fts5.json`; it keeps the original bytes for the historical baseline itself and refuses to record a corpus that fails the quality gate. (#1311)
    - **[Scratch hook in a worktree]:** `block-scratch-outside-docs-tasks.sh` resolves paths against the root of a linked worktree, so `docs/tasks/` and `.harness/.sandboxes/pr_body/` inside an issue worktree are no longer blocked, and it allows the Claude Code session scratchpad in the temporary directory (except PR body and comment files). A PR or comment body outside `.harness/.sandboxes/pr_body/` gets its own reason `pr-body-location` with the FMEA entry `hook-pr-body-location`. (#1328)
    - **[Test selection by testpaths]:** `ticket-diff` test selection honours `tool.pytest.ini_options.testpaths` from the ticket branch's `pyproject.toml`, so a test module of another runner (an e2e suite, a tool's own tests) no longer enters the pytest stage and fails it with exit code 4 before any test runs. Such a `verification-plan-failure` stop with the `configuration` marker carries the FMEA entry `verification-plan-path-rejected` with a recovery scenario. (#1330)
    - **[Test author in an issue worktree]:** The test author runs again for the developer in an issue worktree. `worktree create` seeds the main checkout's installed gitignored runtime (`.claude` hooks, agents, rules, skills and `.harness` without the ledger and `.venv`) into a new or existing worktree, and the Claude adapter sets the worker's `CLAUDE_PROJECT_DIR` to its worktree instead of the coordinator's checkout. The preflight refusals `project_dir_mismatch`, `checkout_mismatch` and a missing runtime file carry an `fmea` field with a recovery scenario. (#1331)
    - **[Clean-room without prompts]:** `make test-clean-room` and `make test-author-probe` run from a terminal no longer ask `harness init` questions in scenarios: a step without explicit input gets an empty stdin. The developer's answer no longer reaches the throwaway project and no longer breaks a scenario such as `recovery_cycle` with `branch_pattern` `master`. (#1302)
    - **[Retry after the rebaser]:** A retry of a rebaser report that rebased the branch and stopped on a failed check no longer leaves the batch without a route: the developer retry continues the rebased HEAD instead of the previous candidate, and a check without code changes goes to `verification`. After acceptance the batch base is pinned to the rebase target, so `dispatch preflight` does not refuse on a snapshot mismatch and no branch reset is needed. (#1306)
    - **[Worker report from a worktree]:** An external `/implement` worker started in an issue worktree again writes its role report with a plain `Write` to the given `report_staging_path`: the `block-scratch-outside-docs-tasks.sh` hook allows a `.json` file directly in `.harness/.sandboxes/scratch/inbox/` of the main checkout of the same repository. Other paths outside the worktree, including other files of the main checkout and the inbox of another repository, are still blocked. (#1322)

## v2.0.3 — 27 November 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.0.3">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: the test author probe tells a model refusal from a hook failure.</p>

??? note "Full notes"

    **Fixed**

    - **[Model refusal in the test author probe]:** `make test-author-probe` no longer fails with `the transcript has no Write call` when the model declines a forbidden step of the guard scenario without a tool call: the probe asks the model to make the call and leave the refusal to the hook, and if the call is still missing, it names the outcome `model_declined` and does not count it as a hook confirmation. The `test-author-probe-*.json` report of a failed call keeps the tool calls and the model's final answer, so the cause can be examined without another paid run. (#1298)

## v2.0.2 — 26 November 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 3 · Changed: 18 · Fixed: 10 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.0.2">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Release Gate for an integration branch · a retry without a commit instead of a dead end · first developer checks by the diff · the adapter inside a worker · /implement coordinator instructions · orchestration progress in the console.</p>

??? note "Full notes"

    **Added**

    - **[Release Gate for an integration branch]:** `integration prepare --ticket "#<epic>" --branch <integration/...>` records the pair of the integration branch head and `base_branch` (or another `integration/*` through `--target`) without a publish batch, when the epic's `## Integration Branch` section names that branch. The integration PR passes `confirm-pr`, a CI or local-QA check of that pair, `handoff` and the tree check after the merge, like a ticket PR; the pair requires the full check, and a `-light` check never confirms it. (#1278)
    - **[Orchestration progress in the console]:** the "Work progress" screen of the TUI and the web console shows the batch timeline with the `auto` policy decisions and the stop of the automatic path, the QA stages in the container with the output tail and the result of each stage, and the state of the worker container: image, engine, teardown and the last stderr lines. The console only reads these data from the console server and the runtime; when the runtime does not answer, the screen names the reason. (#1296)
    - **[Web console light theme]:** the web console follows the system theme: with a light system theme every section is light, with a dark one it looks as before. The theme button in the top bar pins the light or dark theme in this browser and hands the choice back to the system; a narrow screen follows the system theme. (#1296)

    **Changed**

    - **[Fast session list]:** the worker session list of the "Work progress" screen shows 775 sessions within a fraction of a second after the ledger is read, instead of ~8 seconds, and the console keeps answering input meanwhile. The list stays complete, with the same cards and selection by mouse, keys and `alt+1`…`alt+3`. (#1286)
    - **[First developer checks]:** with `verification_plan_policy.ticket_diff_selection` and an `integration/*` target, the first developer gets checks selected by the expected diff (`base..snapshot` plus `--expected-file` from `batch preflight`) instead of the full `developer_verification_commands`: a ticket that changes only skill Markdown runs `lint` without the full pytest suite. The brief's verification plan names the reason `no-tests-in-diff` for the skipped tests. A batch without expected files, the flag off and a default-branch target keep the previous commands. (#1292)
    - **[/implement coordinator]:** after `batch preflight`, `/implement` shows the ticket estimate and offers `/fast-implement` when the ticket changes only documentation or skill texts or fits `fast_threshold`. Before `batch auto-decide` on a failed check, the coordinator finds out whether the diff causes it and, for an unrelated failure, waits for the developer's decision; it judges worker liveness only by `dispatch status`, and under `approval_policy: auto` it runs `batch approve` itself. (#1294)
    - **[Console terms]:** the TUI, the web console and the orchestration health messages name entities as the project glossary does: batch, dispatch and ledger stay in English, «скилл» replaces «навык», «конвейер» replaces «пайплайн», and «консоль» replaces «пульт». (#1296)
    - **[Words, durations and dates]:** the report card, the Orchestration statistics, Repo Map and "Work progress" word check, review, report and file parsing results in the console language. Every duration in the console reads the same way — the two largest units in days, hours and minutes, seconds only under a minute — and dates in the Orchestration history read as everywhere else: `08.11.2026 09:00 UTC`. (#1296)
    - **[Diagnostics keys]:** Diagnostics runs the offline and online checks with `r` and `o`, as Home does, and the "Export — key e" hint no longer repeats the button and the footer. Beside the Offline / Online switch, Home names only the number of skipped checks. (#1296)
    - **[Footer and ledger lock]:** the key row of every TUI screen starts with `esc` and ends with `f1`, `f2` and the command palette. The ledger lock card in the TUI and the web console starts with the state's icon and colour (free, held, not read), and for a live owner the timeout line no longer repeats the verdict. (#1296)
    - **[Loading and check titles]:** every loading or running line in the TUI carries one "in progress" icon, the same as the running status. Home names the checks as Diagnostics and the web console do: "Skill snapshot", "Hook policy", not with separate wordings. (#1296)
    - **[Long value wrapping]:** branches, paths, IDs and commands in the TUI fact tables — the Home and "Work progress" context, the Orchestration analytics, the report details and the session events — wrap at their separators (`/`, `-`, `_`, `.`) to the column width, not inside a word. (#1296)
    - **[Reports and Orchestration layout]:** Reports show the KPIs in one row and give the room to the stage list: at 160×48 every stage is visible, and the report details scroll instead of clipping Dispatch. Orchestration puts the batch history, the ledger lock and the commands right after the KPIs, and the analytics and statistics under the command output; the header links look like links, an empty output says "No output yet", and the repository path is cut from the left as on the Board and Publish screens. (#1296)
    - **[Route and command palette]:** the container route fields are labelled ("Batch", "Role", "Runtime, optional"), no blank band sits under the stage tabs, and the fact groups have readable titles ("Access of role developer") with space between them. The command palette (`Ctrl+P`) offers only "Keys", "Maximize", "Screenshot", "Restart console" and "Quit", and a blank line separates the entries. (#1296)
    - **[Web console wording]:** the web console words states in one form ("In progress", "Report received") and translates the remaining English labels on the Russian screen: «в сети», «Цепочка аудита», «Скиллы», «Проверки», «Evidence устарела», «Одобрение dispatch». Home shows the snapshot age as a duration, and the Board tiles read as phrases: "In an active batch … cannot join another batch", "Updated … ago". (#1296)
    - **[Empty values and summaries]:** a missing value looks the same everywhere: a muted caption-size "no data" with the reason in its tooltip, and a badge without a value (a ticket's SP) is not drawn. Recovery reduces its state to one verdict line and says why "Open recovery" is unavailable; Diagnostics gives the feature list more room and does not repeat the reason in "Switch plan". (#1296)
    - **[One look for every screen]:** on a wide screen Home, the Task Board, "Work progress", Recovery and the container route look like the other sections: the title starts at the same gutter, the subtitle has one size, the header buttons have one height, the primary button is filled, and panel heads and their rows start at one 12 px inset. The filters of every section ("All 7", QA/Review, "Offline/Online") look the same, and the container route fields sit in one row again. (#1296)
    - **[Session as in Claude CLI]:** the Session tab of the TUI Agent activity screen reads as Claude CLI: a message and a tool call start with ●, and the result hangs under the call on └. Code lines keep their numbers in a muted column, the added and removed lines of a diff are coloured, a long output folds to five lines, and `Ctrl+O` shows it in full; the icon legend stays with the Events tab, where a row is an icon and a text without the kind's word. (#1296)
    - **[Symbols instead of emoji]:** the TUI marks statuses, events and sections with one geometric family (● done, ▲ attention, ■ error, ○ skipped, ► running) in the colour of their meaning. The terminal font itself draws these shapes (Consolas, DejaVu Sans Mono, Menlo, Courier New), so the icons share one size and one baseline; the batch timeline shows the event kind (◐ state, ► dispatch, ● report, ◊ decision, ▲ risk) and the role as icons with a legend under the table. (#1296)
    - **[Short dispatch]:** the console, TUI and web, writes a dispatch as `d8e030c3f`: `d` and the first eight digits of the UUID, with the full ID in the web tooltip. The left menu and the Agent activity launch context are narrower: role, runtime, model and effort each take a line of their own, and the empty margins and the subtitle that repeated the role and dispatch are gone. (#1296)
    - **[Compact console screens]:** on a wide terminal the console screens spend no rows on blanks: panels sit border to border, the first panel comes right under the screen title, and the help section headings right under the text. In the web console the list rows (Home, reports, dispatches, checks, sessions) are lower, Agent activity keeps no empty band above the timeline and the statistics, the chart groups of the analytics sit at the usual gap, the Home facts line no longer wraps, and the errors tile reads "Errors · warnings". The narrow layout is unchanged. (#1296)

    **Fixed**

    - **[Publish with pre-QA checks]:** in a project with `assignment_plans` and non-empty `pre_qa_commands`, `dispatch create --purpose publish` and a QA brief without a verification plan no longer refuse with `dispatch brief verification_commands must exactly match its project role configuration`. `dispatch preflight` for publish now refuses in the same cases as `dispatch create`. Batches created earlier continue without a ledger edit. (#1270)
    - **[Retry on a failed verification plan]:** `batch auto-decide` no longer sends the developer to fix-forward when a `verification_plan` stage failed on its own configuration: a `pytest` stage with exit code 4, or a repeat of the same failure with the same output, stops the automatic path with `no-automatic-route`/`verification-plan-failure` and a remedy, and `retry_policy.max_developer_retries` is not spent. A repeated failure of the same stage no longer hides the `carried-items-not-closed` stop. (#1272)
    - **[Status with a long history]:** `dispatch status` without `--batch` and `--dispatch` no longer fails with `the answer would not fit one frame` when the records of all batches do not fit one runtime frame: the coordinator reads them one batch at a time from the same snapshot, so the `/implement` route starts again in a project with a long history. If the answer still does not fit, the command returns a coordinator error with a `remedy` instead of a Python traceback. (#1276)
    - **[Recovery of a writer without a report]:** when a writer made commits and exited without a report, and the runtime recorded that exit, the batch no longer has to be abandoned through `batch abandon`: `batch rewind --to <writer gate> --preserved-commit <HEAD>` accepts such a dispatch, keeps the branch without rewriting history and starts a new writer on the current HEAD. In this state the `remedy` of `batch resume-stop`, `batch rewind`, `dispatch cancel` and `batch resume` names this command instead of each other. (#1282)
    - **[Background checks of the Claude worker]:** the `claude_worker.py` adapter starts `claude -p` with background tasks disabled, and the worker prompt requires checks to run in the foreground, so a headless session no longer loses its report when Claude Code stops background checks 10 minutes after the last turn. If such a stop still happens, `dispatch status` shows the reason `background-tasks-stopped` in `runtime_failure`, not only `blocked`. (#1283)
    - **[Worker steps on the runtime store]:** in a project with the runtime store, the console server finds the dispatch again and serves the worker steps to the "Work progress" screen and the Web console instead of answering `not_found`: the dispatch, its status and checkpoints are read from the store, not from the archived file generation. If the runtime does not answer, the steps request returns `collect_failed` with the reason `ledger unavailable`, and the live feed skips that tick instead of breaking off. (#1285)
    - **["Work progress" screen]:** the console screen no longer freezes in its initial state when the console server is busy with another request or does not know the dispatch: within 1–2 seconds it shows the process, the ledger state, the stream, the heartbeat and the last operation, and the "Session" tab shows the steps from the worker log that the observer reads. If polling does not answer for 10 seconds, the screen shows "⚠ Observation unavailable". The session list loads in the background, so opening the screen no longer blocks the console. (#1281)
    - **[Retry without a new commit]:** a developer retry that needs no new commit reports a `blocked` or `failed` report with an empty `commit_map`, and the batch waits for the coordinator's decision instead of pausing at `abandon-dead-end`. A `completed` report without commits is still refused, but its `remedy` proposes a `blocked` report or a new commit instead of mapping commits that do not exist. (#1290)
    - **[Adapter inside a worker]:** `dispatch send` run from a worker's checks no longer waits 30 seconds for an answer that never comes: the Claude Code adapter keeps its worker in the foreground only when the runtime started the adapter for that same dispatch. So the developer check `pytest -q tests/orchestration tests/memory` passes inside a worker again. (#1291)
    - **[Console interface]:** on a wide screen the console no longer hides the Publish buttons, no longer shows a green QA mark for a failed check and no longer draws empty command description frames; an in-progress stage is marked ▶, and a screen opens with the focus on a visible list. The `b` key now opens the task board everywhere: the Repo Map build moved to `u`, and the timeline of a report card to `t`. The web console tells loading, an empty ledger and a server error apart. (#1296)

## v2.0.1 — 24 November 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 6 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v2.0.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: multiline QA commands · memory on the runtime store · Python import roots · auto path stops on not_closed · delivery with a read-only .git/config.</p>

??? note "Full notes"

    **Fixed**

    - **[Fix-forward dead end on not_closed]:** `batch auto-decide` no longer retries a developer report whose only obstacle is carried items marked `not_closed` with a reason: the automatic path stops with `no-automatic-route`/`carried-items-not-closed`, and a human decides `override-warning` with a note, or `retry`. A developer-retry that creates no commit and marks at least one item `not_closed` now sends a completed report with an empty `commit_map`; such a report stays unclean. (#1265)
    - **[Multiline QA stage command]:** `qa run` no longer refuses with `the QA stage record does not match the immutable evidence` when a stage command contains a newline, for example `bash -c` with a multiline script: the command log writes such a command as one line `$json "<command>"` and reads it back without loss. Single-line commands are written as before, so earlier QA artifacts verify unchanged. The mismatch error now names the number of blocks and stages and no longer suggests a useless rerun. (#1261)
    - **[Memory on the runtime store]:** `harness memory build` and `harness memory rebuild` no longer fail with `memory ledger selector is invalid or unsupported` in a project with a runtime store: the version 4 `ledger.json` selector does not block indexing of file sources. The `ledger` and `qa_finding` types are not indexed in such a project, because `runtime.db` holds their records: the commands list them in `skipped_source_types` and on stderr, and `harness health` names them in `memory.index` and reports why the index cannot be built. (#1260)
    - **[Python import roots]:** ChangeImpact and Repo Map link an import to a file in projects whose import root is not the repository root: the new optional key `repo_map_policy.python_source_roots` sets service and src-layout directories, for example `["api_gateway", "libs/*/src"]`. A name found in several roots gives no edge, and ChangeImpact records the reason `ambiguous-import`; `harness health` warns about a pattern that matches no directory. Without the key, existing edges do not change. (#1259)
    - **[Missed tests without an import edge]:** The verification plan no longer stays `focused` with an empty selection when the graph did not link an import to the changed module: if the name of an unresolved import matches the end of the path of an affected module, ChangeImpact records the reason `unresolved-import`, and pytest widens to `full`. This changes the plans of existing projects without `python_source_roots` that have such imports; standard library names give no reason. (#1259)
    - **[Delivery with a read-only git config]:** `/to-pull-requests` opens PRs and MRs in a sandbox that keeps `.git/config` read-only: it compares a branch without an upstream with the server through `git ls-remote`, opens a GitHub PR with an explicit `--head`, and creates a GitLab MR with `glab api projects/<project-id>/merge_requests -X POST`, because `glab mr create` fails writing that file. The QA gate and attribution hooks recognize this MR creation like `glab mr create`, and `harness health` reports a read-only `.git/config` in the new check `environment.git_config` and names this delivery path. (#1266)

## v2.0.0 — 20 November 2026 {.ah-release-title}

<p class="ah-release-meta">Breaking: 7 · Added: 82 · Changed: 33 · Fixed: 65</p>

<p class="ah-release-summary">Highlights: required Rust runtime and runtime store · ledger version 4 · migrate and rollback with human approval · web console.</p>

Moving from 1.x and rolling back are described in the [upgrade guide](../guides/upgrade-2-0.md); the
supported platforms are on the [Platforms](../project/platforms.md) page.

???+ note "Breaking changes"

    - **[Required Rust runtime]:** Orchestration operational state lives in the runtime store `state/runtime.db`, and only `harness-runtime serve` writes to it. An unavailable runtime gives `runtime_unavailable` and exit code 2 (#792, #801, #807).
    - **[Ledger version 4]:** `harness-runtime migrate` moves ledger version 3 to the runtime store and writes `ledger.json` with `version: 4`; after that, a 1.x installation refuses with exit code 2 (#797).
    - **[File epoch until migrate]:** Coordinator 2.0.0 runs on the file `ledger.json` version 3 until a human runs `harness-runtime migrate`; a version 1 or 2 ledger must first be converted with `coordinator.py ledger migrate`. The container QA, the docker executor, the `recovery` commands and the operational hold need the runtime store, and in the file epoch they exit with code 2 and name `harness-runtime migrate` in the remedy (#814).
    - **[New project on the runtime store]:** A project without orchestration state gets its store from `harness-runtime init` with a human approval, with no file ledger and no `migrate`. The coordinator creates no file ledger on such a project: `batch create`, `batch plan` and `ledger reset` exit with code 2 and name `harness-runtime init` in the remedy. ADR 0036 (#1146).
    - **[Migrate with approval]:** `harness-runtime migrate` and `rollback --to-legacy` require `--approved-by`, `--approved-at`, and `--reason`, and only a human runs them (#803, #826).
    - **[One name for engineering-suite]:** harness 2.0 accepts the suite only as `engineering-suite`. A 1.x installation whose `.harness/harness.lock` or `.harness/integrations.json` records the former suite name replaces it with `engineering-suite` before `harness update`.
    - **[BSL 1.1 license]:** The project moved from MIT to the Business Source License 1.1: non-commercial use is allowed, commercial use needs the licensor's written permission; each version changes to MIT four years after its publication.

The full list of additions, changes, and fixes is in the `[2.0.0]` section of
[CHANGELOG.md](https://github.com/PVMalove/agent-harness-next/blob/master/CHANGELOG.md).

## v1.5.1 — 18 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 4 · Changed: 2 · Fixed: 4 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.5.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Batch verification profiles · Fast developer-retry checks · Lock ledger state.</p>

??? note "Full notes"

    **Added**

    - **[Batch verification profiles]:** The optional `verification_profiles` key in `.harness/orchestration.json` sets the developer and code-review commands for a path scope. `batch create` freezes the commands of the first profile whose `paths` cover every `--allowed-path`. With partial coverage, or without the key, the batch gets the shared lists, and clean-room QA still runs `verification_commands`.
    - **[Fast developer-retry checks]:** The optional `retry_verification` key (`lint` and `test_command`) gives a developer retry the lint commands and one test command for the `related_tests` of its Context Package. Without related tests, or without the key, the retry runs the usual developer commands. The first developer dispatch, code-review, and QA do not change, and `checks_run` is still compared with the brief verbatim (#757).
    - **[Lock ledger state]:** When the ledger is busy, `ledger lock-status` immediately reports who holds the lock, how long it has been held, and when it can be released, without waiting for the ledger to become free. The same summary appears in the orchestration section of the console and updates on the live screen (#759).
    - **[Forced lock release]:** `ledger release-lock --force --approved-by --approved-at --reason` releases a lock at any verdict, only with human approval, and writes an audit record with a checksum that `ledger validate` verifies. No policy, including `auto`, runs the command; in the console it is available with confirmation (#759).

    **Changed**

    - **[Parallel pytest]:** `make verify` runs pytest with up to eight workers instead of four when enough cores are available (#758).
    - **[Windows CI checks]:** The `verify-windows` job is disabled and kept commented out in `verify.yml`, and `windows-latest` is removed from the vector memory probe matrix. Linux checks did not change (#753).

    **Fixed**

    - **[Sandbox worker lock]:** The lock records the PID namespace and the boot of the owner, so `ledger release-lock` no longer takes a foreign process with the same pid for the live owner. The lock of a stopped sandbox worker is released on timeout. Records of the old format are checked as before (#759).
    - **[Cleanup after squash-merge]:** The cleanup step of `/to-pull-requests` checks whether the branch is merged by the PR state, not by `git branch -d`, which always refuses after a squash-merge. The agent offers to delete the local branch to the developer, and the developer runs `git branch -D` (#753).
    - **[Metadata check in an integration branch PR]:** CI no longer checks commit messages that are already in the default branch. Before, a PR that merged a fresh `master` into an integration branch failed on a foreign published commit whose message can no longer be fixed. New commits of the PR are checked as before (#753).
    - **[Console configuration without `project.json`]:** The console configuration section again builds the default `project.json` document. Since 1.5.0 the template contains a placeholder for the test fields, the console did not fill it, and it refused with the error "valid JSON required" (#753).

## v1.5.0 — 18 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 7 · Fixed: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.5.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Test author in fast-implement · Protected build and database · Test author.</p>

??? note "Full notes"

    **Added**

    - **[Test author in fast-implement]:** `/fast-implement` agrees the seam with the developer before the first test. When `test-author-preflight.sh` returns `{"status":"ok"}`, it runs the same Red→Green→Refactor cycle as the developer of the full route: it passes the requirement and the scenario without the algorithm, checks the expectation, adds a skeleton, forbids weakening an accepted expectation, and limits the cycle to three failed calls. An unavailable author, a failed hook, or unavailable isolation keeps the ordinary `/tdd` with a named reason. The coordinator, architect, and QA steps are not added, and the ledger and approvals do not change. The project guide `docs/agents/test-author.md` describes the opt-in, the settings of the protected environment, the supported versions and environments, and rollback. Clean-room checks the full and short routes, a new and an old project without `test_paths`, rollback with a failed hook and with unavailable isolation, a simple test, and the build and database scenarios with a scripted model stub. Only `make test-author-probe` confirms real Claude Code. The quality of tests written by a model is not measured (#557).
    - **[Protected build and database]:** The optional `test_runner.build` and `test_runner.database` prepare fresh artifacts and a separate test database inside the sandbox. The build writes only to empty approved directories through temporary backing directories, and the test reads the artifacts without write access. Sources and configuration stay protected. The database starts only for the selected SQL tests and stops together with them. The schema, the CLI flags, `harness health`, and preflight support the settings without changing projects that do not have them. Clean-room checks a real compiler and PostgreSQL, including rollback and constraints. `HARNESS_REQUIRE_TEST_DATABASE=1` forbids skipping the database evidence (#556).

    - **[Test author]:** The `engineering-suite` installation adds the optional `test-author` subagent, its scoped guard `.claude/hooks/test-author-guard.py`, and the activation check `.claude/hooks/test-author-preflight.sh`. The subagent writes one behavior test and runs it through `run-test.sh`. Writing is allowed only inside `test_paths` (zones of the form `<directory>/**`), `Bash` only for the runner call, and a refusal is returned as a soft JSON with exit code 0 and does not affect the dispatch and the ledger. Preflight enables the author only with valid `test_paths` and `test_runner`, confirmed isolation, a working guard, and project trust accepted in Claude Code (`hasTrustDialogAccepted` for the exact path). Otherwise it answers with one reason (`project_untrusted`, `isolation_unavailable`, and others), and the developer continues the ordinary route. Support is limited to Claude Code. Clean-room checks activation, the three states of missing trust, soft refusals, and a real behavior Red. `make test-author-probe` additionally runs a real Claude Code, which confirms that the scoped hook fires and goes through the Red cycle itself (#554). `make verify` and CI do not run this probe: it needs credentials and spends quota.
    - **[Isolated test run]:** The `engineering-suite` installation adds `.claude/hooks/run-test.sh <test-id>`. The runner runs one selected test in a bubblewrap sandbox. In it, production code, `.git`, and the runner configuration are available to the test and its child processes read-only, host service sockets in `/run` are hidden, and writing is allowed only in the `test_paths` directories, the temporary directory, the cache, and the run reports. The test command is set by the new `test_runner` field in `.harness/project.json`, and `test_paths` is now described in the schema and checked by `harness health`. A new project gets both fields with the flags `harness init --test-path` and `--test-runner-command`; without the flags the fields are not written. Without confirmed isolation, the runner refuses with a clear reason and does not run the test. It returns the result as one short JSON line without the test output (#553).
    - **[Red→Green→Refactor cycle with the test author]:** While `test-author-preflight.sh` returns `ok`, the developer runs every implementation step as a cycle with the test author: passes the requirement, the seam, the public signatures, and the fixtures, checks the expectation against the requirement before implementation, and does not weaken an accepted expectation for Green. The statuses `red`, `needs_skeleton`, and `contract_gap` are handled explicitly. Compilation, import, fixture, and environment errors do not count as Red, and a test that is green at once is not accepted. After three failed calls in a row for one test, the ordinary blocker applies, and there are no new dispatches or ledger states. A clean-room scenario with a scripted model stub checks the cycle (#555).
    - **[External runtime adapters]:** Claude Code and Codex run a separate worker in the assigned checkout with the parameters from the brief. The CLI installs and updates the adapters together with `backend-orchestration`, and the console settings show their state and require a review with confirmation. Local files are protected from implicit replacement. The shared seed adds six permissions for observing orchestration (#715).

    - **[Claude worker launch in an issue worktree]:** The `backend-orchestration` installation adds `.harness/adapters/claude_worker.py`, a runtime adapter for `transport: external`. The Agent tool cannot start a subagent in an existing checkout (the subagent starts in the main checkout, and `EnterWorktree` rejects it there), so a Claude in-process worker cannot start in `worker_worktree`. `dispatch send --adapter` runs the adapter in `worker_worktree`, and the adapter starts a detached headless `claude -p` with the model, effort, and `allowed_tools` from the brief and with `dontAsk`. The adapter lies outside the hashed runtime package, so installing it does not change the pin of an open batch. The skill `implement` and the guide `worktrees.md` describe both paths: the adapter gives a real cwd, while an in-process subagent works by absolute paths and `git -C`, and its self-report proves the checkout it works in, not the cwd (#718).

    **Fixed**

    - **[Recovery of unfinished development]:** `batch rewind --preserved-commit` keeps the explicitly confirmed commits and the uncommitted files of a stopped writer that are listed through `--preserved-file`, when the writer has no report or checkpoint. The next run checks the preserved checkout. The history, the manual approvals, and the retry budgets are kept (#733).
    - **[Candidate after rewind]:** The history and the ledger check use the `source_dispatch_id` of the candidate registration, so a repeated rewind after registration keeps the ledger readable (#715).

## v1.4.6 — 14 October 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.4.6">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Repeated batch base · Context Package.</p>

??? note "Full notes"

    **Fixed**

    - **[Repeated batch base]:** A batch created on a branch that has commits of an earlier batch of the same ticket counts its changes from `branch_start_commit`, not from `integration_base_commit`. The developer and publish reports, `scope_warnings`, the checkpoint, and the risk assessment no longer include foreign commits in `changed_files`, `commit_map`, and `review_scope`. `risk assess --base-commit` accepts this base. A superseding batch and the brief count as before (#686).
    - **[Context Package]:** A large Python file among the starting files enters the package as a symbol index with line ranges, not as a whole. If the package does not fit the token limit, the heaviest starting files are replaced with an index instead of `dispatch create` and `dispatch propose` refusing (#687).

## v1.4.5 — 13 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 6 · Fixed: 3 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.4.5">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Stages in console reports · Stage filters and order · Time to PR.</p>

??? note "Full notes"

    **Added**

    - **[Stages in console reports]:** The "Reports" section shows all recorded stages, including stages without a report, not only completed reports. A stage without a report opens the batch timeline, and the list is refreshed with the `r` key or the ↻ button (#676).
    - **[Stage filters and order]:** Stages are selected by status and by completeness (all, incomplete, complete), together with the previous filters by ticket, role, result, and date. The order is set by time, ticket, role, or status in both directions, and stages with unknown time stay at the end (#676).
    - **[Time to PR]:** The list and the batch timeline show the start of work and the time to PR creation, which the console reads through `gh` or `glab` on entry and on refresh, without writing to the ledger. If the request fails, the value stays "unknown", and if there is no PR, the console writes "PR not created yet" (#676).
    - **[Startup assessment in dispatch status]:** `dispatch status` shows the `startup` assessment for each dispatch: the worker state (`absent`, `reported`, `rejected-at-startup`, `stopped`, `live`, or `unknown`), the failure classification, and what remains unknown. Capacity, rate-limit, and service-unavailable are distinguished from each other and separated from code defects (#679).
    - **[Adapter flag check]:** `dispatch send` compares `--adapter-arg` with the adapter's `dispatch --help` and rejects an unsupported flag before it passes the brief, leaving the dispatch approved and unsent. If the help does not answer, the reason goes into `adapter_preflight` as a limitation, not as a confirmation of capabilities (#679).
    - **[Runtime probe without a worker]:** `dispatch runtime-probe` checks the app-server runtime against the brief: the model in `model/list`, the `thread/start` fields, and one `turn/start` on a read-only thread without tools. A capacity, rate-limit, or unavailability error after `thread/start` gives a classified failure, not READY. The probe writes nothing to the ledger and does not replace the model self-report (#679).

    **Fixed**

    - **[List recommendation in setup]:** An accepted recommendation for a list field updates the selection checkmarks, and later edits are kept. A partial selection no longer distorts the draft JSON (#676).
    - **[Premature abandon]:** The warning about a silent dispatch and the recovery messages name the read-only commands `batch auto-report`, `batch decision-packet`, `dispatch status`, and `ledger validate`, and offer waiting, `resume-stop`, or `rewind`, while `batch abandon` stays a separate human decision. An exhausted infrastructure retry budget keeps the batch in the stopped state until a human chooses, and the counters are not reset (#679).
    - **[Restart of an unknown worker]:** `batch resume-stop` refuses if `dispatch status` shows the worker in the state `live` or `unknown`, until the operator stops the worker through the runtime and repeats the command with `--runtime-stopped`. The previous path for a rejected self-report, a report, and a startup failure does not change (#679).

## v1.4.4 — 12 October 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 1 · Changed: 1 · Breaking changes: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.4.4">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Report statuses · High-risk machine fields · Strict report enums.</p>

??? note "Full notes"

    **Fixed**

    - **[Report statuses]:** `blockers` and `risks` separate the system status `none | present` from the description, including both review axes, the checkpoint, and the continuation. Policies read the status, and an invalid report is rejected before it is written, with a fix hint. A repeated submission keeps automatic acceptance (#672, #674).

    **Changed**

    - **[High-risk machine fields]:** Separate enums set the results of integration checks (`passed / failed`), the retry reasons and routes, and the batch and dispatch states. The values are checked at the read and write boundaries. Unknown literals do not become evidence of success or a new state. The transition rules, the approvals, the SHA bindings, and the spending of the retry budget are kept (#674).

    **Breaking changes**

    - **[Strict report enums]:** `blockers` and `risks` require the object `{"status": "none", "details": ""}` or `{"status": "present", "details": "description"}`, and the check result must be exactly `pass`, `fail`, or `not_run`. Old strings, `passed`, `not-run`, and `not_run_architect_read_only` are no longer accepted. Saved reports are not rewritten (#672, #674).

## v1.4.2 — 12 October 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.4.2">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Report check results.</p>

??? note "Full notes"

    **Fixed**

    - **[Report check results]:** `report submit` accepts the equivalent `pass` and `passed`, saves success as `pass`, and saves a check that was not run as `not_run`. The old `not-run` is accepted for compatibility. Saved reports are read without being rewritten. Unknown results are rejected with a hint before the report is written, and they no longer stop the automatic path after submission (#669).

## v1.4.1 — 12 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 6 · Changed: 2 · Fixed: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.4.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Harness update in the console · Seed file selection · Console language.</p>

??? note "Full notes"

    **Added**

    - **[Harness update in the console]:** A separate screen shows the versions, the drift of managed files, and a line-by-line diff, and offers the update mode and a confirmed run (#668).
    - **[Seed file selection]:** The `harness update` command accepts the repeatable flag `--force-seed-file PATH`, which overwrites only the listed seed files, and `harness diff --json` lists the differing seed files in the `seed_differing` field. The console lets you select the files with checkmarks (#668).
    - **[Console language]:** The `F2` key switches the interface between Russian and English, including on screens that are already open. `HARNESS_CONSOLE_LANG` sets the initial language (#668).

    - **[Menu instead of JSON in setup]:** Entries of nested blocks (for example, `assignment_plans`) and lists of strings are edited with menu items: add an entry (with settings copied from an existing one), configure, delete. The "As text (JSON)" button returns to editing as text, and a block with fields shows a summary instead of the whole JSON (#668).

    - **[Repo Map settings]:** The "Settings" tab in the Repo Map window switches the map mode `minimal`/`full`, opens the wizard on `repo_map_policy`, installs the parsers of the selected languages, and manages project memory: initialization (enabling with the default sources and `harness memory build`), synchronization, rebuild, and the wizard on `memory_policy`. The "Diagnostics" tab checks HEAD, the mode, the parser bundle, the coverage of project languages, the built map, and the memory, and suggests what to fix (#668).
    - **[Parser installation]:** The command `harness parsers install <repo> --language <language>` downloads only the needed pinned wheels from PyPI, verifies SHA-256, and assembles a bundle in the local registry, and `harness parsers status` shows for which languages it is usable (#668).

    **Changed**

    - **[Unified console style]:** All screens are framed after the model of the main one: a top line with the version, the branch, and the check counters, a colored result log, and unified buttons and menu sizes. The title shows the commit of the selected project (#668).
    - **[Configuration versions directory]:** Versions are stored in `.harness/config_versions/` instead of `.harness/config-versions/`. Versions from the previous directory are moved on first access, so nothing is lost, and the storage path is visible on the setup and versions screens (#668).

    **Fixed**

    - **[Copy and paste in the console]:** Ctrl+C and Ctrl+V work with the system clipboard (Wayland, X11, macOS, Windows, WSL), not only with the application buffer (#668).
    - **[AI hint response]:** A CLI response in a code block or with an encoded value is accepted, and a refusal names the reason instead of the general "unsuitable recommendation" (#668).

## v1.4.0 — 11 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 5 · Changed: 3 · Fixed: 3 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.4.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Setup in the console · Configuration versions · Connecting another project.</p>

??? note "Full notes"

    **Added**

    - **[Setup in the console]:** A step-by-step wizard explains the parameters of `project.json` and `orchestration.json`, marks the recommended option, and takes project features into account (Makefile, stack, default branch). The wizard checks the draft, links errors to steps, and applies the files after a review of the differences (#663).
    - **[Configuration versions]:** Both JSON configurations are saved as a version in `.harness/config-versions/` without being applied, from the setup menu, and are restored with an automatic backup of the current set. A damaged version stays in the list with the reason, and a version from another Harness release is marked with a warning (#663).
    - **[Connecting another project]:** The main screen leads through the steps "choose a project → preliminary checks → installation → setup → final diagnostics" for the selected Git project. The installation goes through the same confirmation form as the Harness section, and an update keeps the set of capabilities that is already installed (#663).
    - **[Diagnostics on connection]:** The report separates what was checked from what was skipped, and the analysis of sandbox settings from actual access. The online GitHub/GitLab checks and the local fixes run as separate actions (#663).
    - **[Optional AI hints]:** The wizard uses the current authorization of an available Codex CLI or Claude Code CLI, compares up to four options, and explains the choice. The CLI status is determined without a request to the model. If the CLI is unavailable, the wizard continues with the ordinary hints (#663).

    **Changed**

    - **[Reading the configuration]:** Health, memory, and the coordinator read `project.json` and `orchestration.json` as a consistent pair through `harness/configuration.py`, so they do not see a mixed set during a write. Writing and versions are moved to `harness/configuration_store.py` and are not part of the installation into target projects (#663).
    - **[Console: screen workers]:** On close, the dashboard cancels only its own background checks, not the workers of child screens (#663).
    - **[Configuration schema]:** `branch_pattern` in `project.schema.json` got `format: regex`, and `harness health` rejects an invalid regular expression. In `orchestration.schema.json`, the `infrastructure_retry_policy` block is moved to the top level of `properties`, and `effort` is limited to the enumeration `none … ultra` (#663).

    **Fixed**

    - **[Paths with symbolic links]:** Reading the configuration no longer wrongly rejects a repository opened through a symbolic link or a relative path (#663).
    - **[Backup before writing]:** References to environment variables such as `TOKEN=$CI_TOKEN` are not counted as a secret, and a refusal because of a secret names the file (#663).
    - **[CLI helper response]:** CLI warnings in stderr no longer spoil the structured response, and the line "Not logged in" is no longer counted as a Codex CLI login (#663).

## v1.3.2 — 11 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 3 · Changed: 4 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.3.2">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Manual orchestration recovery · Conditional stage acceptance · Retry threshold for review findings.</p>

??? note "Full notes"

    **Added**

    - **[Manual orchestration recovery]:** A stopped `auto` batch can be resumed with the `batch resume-stop` command, and the `batch rewind --to` command returns it to a previous stage. Accepted reports and decisions are kept, `ledger validate` checks the log without writing, and an early failure with code 429 no longer needs a checkpoint (#662).
    - **[Conditional stage acceptance]:** If a report is stopped only by an infrastructure failure and the work looks complete, a human accepts the stage with the command `batch decide --decision accept-conditional --infrastructure-failure`. The pipeline goes on, and publish waits until a later gate independently confirms the stage. `batch resume-stop` now also recognizes an infrastructure reason in the text of a blocked report. The decision stays with the human (#662).
    - **[Retry threshold for review findings]:** The parameter `auto_retry_min_severity` and the flag `batch create --auto-retry-min-severity` set the severity of review findings from which `auto` sends the work to a retry. The default is `info`: the previous behavior does not change (#662).

    **Changed**

    - **[Viewing an auto report does not write a stop]:** The `batch auto-report` command only reads the state. `batch auto-decide` writes the stop: the batch moves to `paused`, and a human resumes it from there (#662).
    - **[Unified abandon]:** Both refusal paths write `abandoned` with `last_accepted`, so `batch create --supersedes` accepts either of them (#662).
    - **[Worker directory check]:** For architect, developer, conflict-resolver, database-migrations, messaging-integration, and code-review, the working directory check is mandatory regardless of `worker_attestation_required`. An explicit `--worktree` is checked in `dispatch preflight` and `dispatch send` (#662).
    - **[Stricter batch resume]:** The `batch resume` command refuses for a batch with `approval_policy: auto`, a recorded stop, or a manual recovery. For them, use `batch resume-stop` (#662).

## v1.3.1 — 9 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 18 · Changed: 13 · Fixed: 26 · Security: 4 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.3.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Bounded infrastructure retries · Technical Russian rules · Separate QA environment preparation.</p>

??? note "Full notes"

    **Added**

    - **[Bounded infrastructure retries]:** A project may allow QA and publish retries after access is confirmed to be restored. The coordinator keeps the approved boundaries, the budget, and the earlier reports (#619).
    - **[Technical Russian rules]:** The writing rules for documentation and the changelog are collected in `docs/technical-russian.md`: coherent text, exact terminology, and the Keep a Changelog format without a limit on sentence length (#645).
    - **[Separate QA environment preparation]:** The `qa_preparation` parameter separates environment setup from the execution of code checks. An infrastructure failure no longer spends the developer's attempts (#618).
    - **[Access rights check]:** The coordinator checks access rights before QA, Git, and publish run. If rights are missing, the coordinator stops the operation and prints a fix instruction (#617).
    - **[Git error classification]:** The coordinator determines the exact cause of a failure in Git operations. The system no longer replaces an access denial with a merge conflict error (#617).
    - **[Automatic path auto]:** With `approval_policy: auto`, the coordinator goes from `batch approve` to an accepted publish without a human. The policy approves each step, and `batch auto-decide` makes the decisions on reports and writes them as `policy:auto` with evidence (#643).
    - **[Stops and final report]:** A closed list of stops ends the automatic path and passes each next step to a human. The `batch auto-report` command prints the final report before a PR is opened. Only a human opens the PR (#643).
    - **[First commit of grilling documents]:** `/to-spec` commits the changed grilling documents (`CONTEXT.md`, `CONTEXT-MAP.md`, ADRs in `docs/adr/`) as the first `docs: …` commit in the new integration branch of the epic, and publishes the branch with this commit. The current checkout switches to the new branch, and unrelated changes do not enter the commit. The hook `block-direct-master.sh` allows only this commit and only before the branch is published (#644).
    - **[Carrying over incomplete items]:** A read-only role lists the unfinished items of the brief in `incomplete_items`. The coordinator passes them to the target role through `--carry-incomplete` or repeats the stage with a narrowed retry (#501).
    - **[Tooling restart with changes]:** A tooling restart after a failure inherits the uncommitted changes of the developer. The developer continues the work without losing edits (#502).
    - **[Developer fix-forward]:** The `developer-retry` brief carries a closed list of carried-over items, and the report closes each item. The coordinator rejects the report if the history after the snapshot is rewritten (#503).
    - **[Rebase inside a retry]:** The route `rebase-fix-forward` carries the developer's work onto a new target inside the retry. The coordinator checks the carried commits through `rebased_from` and patch-id (#504).
    - **[Superseding batch]:** The command `batch create --supersedes` continues the work after `abandon` in a new batch. The new batch carries over the accepted architect plan and the last accepted candidate (#506).
    - **[Delta-review after fix-forward]:** Code-review after a fix-forward checks only the changes of the fix. The coordinator switches the review to full mode if the conditions of delta-review are not met (#625, #628).
    - **[Role access policy]:** The configuration sets the access of roles in modes that do not depend on the transport. The coordinator passes work to a role only after the worker's access is confirmed (#624).
    - **[QA evidence for the hook]:** The hook `require-qa-gate` accepts the QA evidence of the same HEAD that the coordinator accepted. A repeated `make verify` before a PR is no longer needed (#631).
    - **[Verify help]:** The command `scripts/verify.py --help` describes the verification stages and runs nothing. An unknown argument ends the command with code 2.
    - **[New Archify diagrams]:** The directory `docs/diagrams/` got five diagrams: project memory, the path `approval_policy: auto`, PR continuation, recovery routes, and module seams. Each diagram has a PNG preview.

    **Changed**

    - **[Context package refresh]:** The coordinator automatically creates a new context package when the memory sources change. The command `dispatch create` no longer fails with a stale context error (#636).
    - **[QA resource cleanup]:** The command `qa run` correctly releases the queue and resources on any error. The process does not hang and does not block the next runs (#617).
    - **[Warnings about change boundaries]:** Going outside the allowed paths now produces a warning instead of a hard refusal. The operator confirms such a change with the explicit action `override-warning` (#633).
    - **[Requirements for the auto configuration]:** The configuration check and `harness health` reject `approval_policy: auto` together with `human_approval_gate: tty`, or without `worker_attestation_required: true` (#643).
    - **[Auto batch after a configuration change]:** A batch created with `approval_policy: auto` approves steps by policy only while the project configuration selects `auto`. After the policy changes in the configuration, each transition of such a batch requires `--approved-by` and `--approved-at` (#643).
    - **[Git time limit]:** The harness limits the time of Git calls in hooks, the coordinator, `harness health`, cleanup, and installation. A hung or missing Git ends the command with an instruction and does not block the session.
    - **[Clean-room step limit]:** Each step of the clean-room check is limited in time. A hung step ends the check with a clear error instead of an idle CI.
    - **[Documentation in technical Russian]:** The README, the harness guide, and the backend orchestration guide are rewritten in living, coherent language by the rules of `docs/technical-russian.md`, without choppy phrases. Facts, links, and commands did not change.
    - **[Developer documentation separated from agent documentation]:** The guide `harness-guide.md` and the guide `backend-orchestration.md` are moved from `harness/docs/` to `docs/` and are no longer copied to `.harness/docs/` of the target project. The installation and `harness update` deliver only `technical-english.md` and `project-memory.md` to agents, and `harness update` removes stale copies of the guides.
    - **[Archify 3.0.1 diagrams]:** All diagrams in `docs/diagrams/` are rebuilt with the latest stable release, Archify 3.0.1, and the PNG previews are updated. The earlier diagrams were built with the candidate `2.17.0-dev.1`.
    - **[Diagrams of specific processes]:** The identical "input → work → result" diagram is removed from the pages of skills, hooks, and agents, and the `skill-contract-fill.*` files are deleted. The pages `/implement`, `/to-spec`, `/to-tickets`, `/wayfinder`, `/fast-implement`, `/triage`, `/qa-gate`, `/to-pull-requests`, `/grilling`, `coordinator`, and `playbook` show a diagram of their own process.
    - **[Orchestration configuration example]:** `orchestration.example.json` enables `approval_policy: auto`, parallel batches (`concurrency_budget: 5`), all eight roles with `transport`, `default_runtime`, and `write_paths`, `tool_policy`, `test_path_patterns`, and the Repo Map gate `min_tier`. The orchestration README describes the setup by this example without mentioning stale zones. The check lists stay empty: the project fills them.
    - **[Console help]:** The "Documentation" section in `harness console` refers to `harness --help` and `.harness/orchestration/playbook.md` instead of the guides that no longer exist in the project.

    **Fixed**

    - **[Tracker failure reason]:** `harness health --online` names the reason for a `git ls-remote origin` failure: credentials, a TLS certificate, a proxy, or the network. The hint points to the fix, and stderr, the `origin` URL, and credentials do not enter the output (#626).
    - **[unittest test discovery]:** `harness install` no longer installs `.harness/__init__.py`, and `python -m unittest` from the project root finds the project tests again. `harness update` removes this file from an earlier installation (#626).
    - **[Tracker in memory sync]:** `harness memory sync` takes the tracker from the `tracker` field in `.harness/project.json` and keeps the subgroups of the project path. The command explicitly addresses the host in `gh` and `glab` (#626).
    - **[Closure after rebase]:** The closure of carried-over items after `rebase-fix-forward` accepts only commits of the retry chain. Carried copies of earlier commits no longer close items (#627).
    - **[Batch preparation in implement]:** `/implement` prepares a batch only from English agent sources. Russian documentation no longer enters the preparation procedure (#641).
    - **[False commit blocking]:** The hook `block-direct-master` no longer blocks a command from a variable if the word `commit` appears only in an option. Commands without `git commit` and `git push` pass (#642).
    - **[False QA pass]:** The QA gate ran only the first part of a string command of the form `python a.py && python b.py`. Now the shell runs the whole chain, and the gate sees every failure.
    - **[Hooks on Python 3.9]:** The project hooks work on Python 3.9 again. Before, an import error blocked any Bash command.
    - **[Order of auto stops]:** The `auto` policy looks for a stop in this order: integrity, budget, route. An exhausted budget no longer hides an integrity violation.
    - **[Review blockers in auto]:** The `auto` policy does not accept a review report if the Standards or Spec axis names `blockers`. Such a report stops the automatic path until a human decides.
    - **[Auto final report]:** `batch auto-report` shows the coordinator findings that are not yet in the brief. The report counts the budget spent on one dispatch, and the hint for the next step takes a policy change into account.
    - **[Ledger cleanup]:** `ledger clean` no longer deletes the checkpoint of live batches. If a batch record is unreadable, the command refuses and deletes nothing.
    - **[Retry after a policy decision]:** An infrastructure retry checks the hash of the QA report. A report changed after the decision no longer allows a new brief.
    - **[Dispatch publish]:** `dispatch publish` limits the time of `git push` and checks the branch on the remote exactly. A hung push no longer holds the ledger lock.
    - **[Releasing the QA queue]:** An interrupted `qa run` releases the lease and the QA queue. Taking the queue with `integration local-qa` no longer breaks dispatch recovery.
    - **[Checkpoint after a base shift]:** The coordinator compares the developer checkpoint with the report base after the integration branch shifts. Files from upstream no longer cause a false refusal.
    - **[Conflict resolution]:** `integration resolve` after a race with the target names the created batch and the exact `batch abandon` command. A repeated resolve passes after that.
    - **[Local QA check]:** `integration local-qa` correctly reports that the branch is not based on the target. `context-package register` compares `--base-commit` with the actual base of the package.
    - **[Non-UTF-8 files]:** The coordinator reads a diff with files in legacy encodings without crashing. A report or role manifest that is not UTF-8 gives an error with an instruction.
    - **[Context Package]:** Context Package includes changed files with non-ASCII names and nested ADRs. A Git failure while building the package gives an error with an instruction.
    - **[Repo Map resilience]:** Repo Map goes into degraded mode with a damaged lock, a policy that is not UTF-8, and a bundle read error. The cache no longer leaves temporary files.
    - **[Project memory]:** Memory accepts glob patterns in the project root. A busy index gives the error "memory writer busy".
    - **[Integration inventory]:** The installer no longer overwrites an unreadable `.harness/integrations.json`. The command asks to fix the file and keeps the project entries.
    - **[Delivery statistics]:** The statistics report checks the rate card and gives an instruction for unreadable files. Damaged ledger records no longer interrupt the report.
    - **[Console harness console]:** The console screens show the error of a background run instead of the endless status "running…". The dashboard captures command output by default.
    - **[qa-gate summary]:** The `qa-gate` summary reports `Status: ERROR` if the command cannot be run. `diff_coverage` counts changed files with non-ASCII names.

    **Security**

    - **[Push from an issue branch]:** The hook `block-direct-master` blocks `git push --all`, `--branches`, `--mirror`, and glob refspecs. Such pushes could update `main` or `integration/*`.
    - **[Private names check]:** `check_private_terms` blocks publication if Git did not answer in time. Before, a timeout skipped the check.
    - **[Ledger generation directory]:** The ledger rejects a generation name with path separators. The pointer no longer leaves the ledger directory.
    - **[Vendor snapshot list]:** The vendor snapshot check compares the list of files in `SHA256SUMS`, not only their count. An extra or repeated line no longer hides an unchecked file.

## v1.2.0 — 2 October 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 8 · Changed: 1 · Fixed: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.2.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Project memory (RAG): a computed SQLite FTS5 cache of "how this was solved before" based on local sources (ADRs, glossary, task archive, Completion reports, QA findings, and Lifecycle ledger) · Commands harness memory: build (cache build), search (search with BM25 ranking), rebuild (full rebuild), sync (sanitized snapshot of tickets and PRs from the tracker), and eval (offline quality evaluation) · Frozen memory pointers in Context Package: selection of relevant cards by the goal and DoD of the ticket with metadata (title, status, path, hash) without including untrusted source text; support for the --no-memory flag, quotas by source type, and a token limit inside the package budget.</p>

??? note "Full notes"

    **Added**

    - Project memory (RAG): a computed SQLite FTS5 cache of "how this was solved before" based on local sources (ADRs, glossary, task archive, Completion reports, QA findings, and Lifecycle ledger).
    - Commands `harness memory`: `build` (cache build), `search` (search with BM25 ranking), `rebuild` (full rebuild), `sync` (sanitized snapshot of tickets and PRs from the tracker), and `eval` (offline quality evaluation).
    - Frozen memory pointers in Context Package: selection of relevant cards by the goal and DoD of the ticket with metadata (title, status, path, hash) without including untrusted source text; support for the `--no-memory` flag, quotas by source type, and a token limit inside the package budget.
    - Memory evidence base in the Completion report: the fields `used_memory` (sources used) and `lessons` (lessons learned).
    - Project memory diagnostics in `harness health`: a check of SQLite FTS5 availability, the `memory_policy` configuration, the freshness of the index, and the tracker snapshot.
    - Shared index for linked worktrees: reading the local index of the main checkout without re-indexing.
    - Offline golden gate of search quality on a corpus of tickets, with measurement of recall@k and the noise level.
    - Documentation and a guide to project memory (`harness/docs/project-memory.md`) and to the procedure for updating existing projects in `harness/docs/harness-guide.md`.

    **Changed**

    - The project configuration `.harness/project.json` supports the optional sections `memory` and `memory_policy` (memory is off by default, existing projects keep working without opt-in).

    **Fixed**

    - Prevented the asyncio loop shutdown from hanging in console tests and added limited Windows verify diagnostics.

## v1.1.1 — 2 October 2026 {.ah-release-title}

<p class="ah-release-meta">Fixed: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.1.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: Backend orchestration: a developer report retry without accept no longer leads the batch into a dead end · Backend orchestration: dispatch create runs the same brief checks as dispatch send, including the link between the candidate and the risk assessment.</p>

??? note "Full notes"

    **Fixed**

    - Backend orchestration: a developer report retry without `accept` no longer leads the batch into a dead end. The next developer dispatch pins `snapshot_commit` to the candidate of this report, is created and sent, and its commits continue the history of the candidate: `commit_map` counts only the new commits. A risk assessment can be registered for such a candidate, and it does not open code-review/QA. A retry after an accepted candidate works as before.
    - Backend orchestration: `dispatch create` runs the same brief checks as `dispatch send`, including the link between the candidate and the risk assessment. A brief that send is certain to reject is no longer issued, and the remedy names the needed command.

## v1.1.0 — 28 September 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.1.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: <code>harness uninstall</code> fully removes the harness from a project · the Harness section in <code>harness console</code>: plan and application of the removal (enter UNINSTALL).</p>

??? note "Full notes"

    **Added**

    - `harness uninstall <repo>`: full removal of the harness from a project — `.harness/`, discovery links, seed files, `AGENTS.md`, `CLAUDE.md`, and the harness lines in `.gitignore`. Without `--apply` it prints a plan. `--apply --confirm UNINSTALL` applies it, first copying the files changed by the project and the project data of `.harness/` to `.harness-uninstall-backup/<time>/`. With active orchestration batches, the removal is rejected.
    - `harness console`, Harness section: plan and application of the harness removal (enter `UNINSTALL`).

## v1.0.1 — 28 September 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 1 · Changed: 3 · Fixed: 1 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.0.1">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: harness console, Harness section: the commands update --force-managed-files and update --force-seed-files, a preview of hard cleanup; the soft/hard cleanup commands (plan and application) are grouped after the installation commands · harness console: the background is set only on the screen — the other elements are transparent and separated by frames with titles (the top bar with the menu icon ☰, command "Output", Diagnostics, Reports, report, timeline, QA logs, Help, Repo Map); the selected item of lists, tree, and tabs and the button under the cursor are highlighted with color, without fill · harness console, Dashboard: "Status" lists the health errors and warnings, Repo Map facts are printed one per line; the panel scrolls inside the frame.</p>

??? note "Full notes"

    **Added**

    - `harness console`, Harness section: the commands `update --force-managed-files` and `update --force-seed-files`, a preview of hard cleanup; the soft/hard cleanup commands (plan and application) are grouped after the installation commands.

    **Changed**

    - `harness console`: the background is set only on the screen — the other elements are transparent and separated by frames with titles (the top bar with the menu icon `☰`, command "Output", Diagnostics, Reports, report, timeline, QA logs, Help, Repo Map); the selected item of lists, tree, and tabs and the button under the cursor are highlighted with color, without fill.
    - `harness console`, Dashboard: "Status" lists the health errors and warnings, Repo Map facts are printed one per line; the panel scrolls inside the frame.
    - `harness console`: the "Offline checks" button on the Dashboard and in Diagnostics runs the offline checks again.

    **Fixed**

    - `harness console`: in a low window, the Harness and Orchestration panels no longer overlap — the lists of states and commands scroll inside their frames.

## v1.0.0 — 28 September 2026 {.ah-release-title}

<p class="ah-release-meta">Added: 10 · Changed: 2 · <a href="https://github.com/PVMalove/agent-harness-next/releases/tag/v1.0.0">Open on GitHub</a></p>

<p class="ah-release-summary">Highlights: The first stable release of the portable Agent Harness with capability snapshots, the installation CLI, orchestration, and Repo Map · A GitHub Release with the installation archive, SHA-256, and notes from this section; it is published automatically after a merge into master if the version tag from harness/VERSION does not exist yet · A managed example <code>.harness/orchestration.example.json</code>.</p>

??? note "Full notes"

    **Added**

    - The first stable release of the portable Agent Harness with capability snapshots, the installation CLI, orchestration, and Repo Map.
    - A GitHub Release with the installation archive, SHA-256, and notes from this section. It is published automatically after a merge into `master` if the version tag from `harness/VERSION` does not exist yet.
    - A managed example `.harness/orchestration.example.json` for `backend-orchestration`: it is updated on `init`, `adopt`, and `update`. `init` creates `.harness/orchestration.json` from it once.
    - The orchestration reference `harness/orchestration/README.md`: the structure of the coordinator and all fields of `orchestration.json` with defaults.
    - README: a catalog of all skills with descriptions in Russian, and instructions for `harness health` and `harness console`.
    - Russian descriptions of project agents in `docs/agents/` with a full translation of the manifests and `docs/agents/README.md`.
    - `harness console`: a warm theme in a terracotta and amber palette, the harness mark with an installation description on the main screen, status coloring in Diagnostics, and the `Help` section (also `F1`).
    - `harness console`: in the Harness section — the installation state and pipeline usage; in Orchestration — pipeline statistics and the batch history with a filter by state and a jump to the timeline.
    - The reference `harness-guide.md` is rewritten: navigation by tasks, cheat-sheet tables, examples of commands and output, and eight new Archify diagrams (choosing the installation command, `/to-spec`, `/wayfinder`, `/fast-implement`, `/tdd`, the `status::*` labels, and two end-to-end examples).
    - All 23 diagrams in `docs/diagrams/` pass `archify finalize` (validate, deliver, check, browser-check). The previews are regenerated, the reference images ship next to it in `harness/docs/diagrams/`, and `scripts/verify.py` compares them with `docs/diagrams/previews/`.

    **Changed**

    - The global layer installer is renamed to `bin/install-global.py`: run `python3 bin/install-global.py ...`.
    - The harness reference and the backend orchestration guide are moved from `docs/agents/` into the managed snapshot `.harness/docs/{harness-guide,backend-orchestration}.md` (the source is `harness/docs/`) and are updated by the `harness update` command. The earlier copies in `docs/agents/` of the target project are no longer used and are deleted manually.

</div>

## See also {#see-also}

- [Updating Harness](../guides/update.md): how to move a project to a new version.
- [Upgrade to 2.0](../guides/upgrade-2-0.md): the order of the move from 1.x and back.
- [Releasing a version](../guides/release.md): how to keep the same kind of version history in your project.
- [Harness next releases](../agents/releases.md): how harness is published and how to check a release archive.
- [Hook installation and update](../hooks/install-and-update.md): what happens to hooks when the version changes.
