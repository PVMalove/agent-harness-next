# Context for roles

A [Context Package](../../concepts/context.md) pins sources, tests and decisions for a role. The coordinator checks its size and freshness before dispatch. It guides reading but does not replace result verification.

[Orchestration overview](../../backend-orchestration.md)

## Discovery Context and Context Package {#discovery-context-and-context-package}

The Discovery Pipeline carries verified context from design to dispatch. [`/grilling`](../../skills/grilling.md) maintains a
`Live Artifact` with candidate paths, but adds a path only after the user explicitly agrees.
[`/to-spec`](../../skills/to-spec.md) saves the approved list in the epic under `## Relevant Files (Discovery Context)`.
[`/to-tickets`](../../skills/to-tickets.md) assigns each path to a suitable tracer-bullet ticket and builds the Path inventory. A single
cheap advisory call may add only exact dependencies from this Path inventory. Its output is
neither evidence nor authority.

Before the first dispatch, the coordinator may register a deterministic Context Package in the
ledger:

```bash
python .harness/orchestration/coordinator.py --repo . context-package register \
  --batch <batch-id> --candidate-commit <candidate-sha> \
  --symbol-graph-depth 1 --min-starting-files 5 --max-starting-files 10 \
  --max-package-tokens 60000
```

The package build does not call an LLM and works from pinned base/candidate commits. The package contains
the exact diff, starting files with reasons (at most `context_package_policy.max_starting_files`, 30 by
default), a bounded symbol/dependency graph, related tests,
short ADR/precedent cards, the SHA-256 of each included file, the byte size, and a conservative token
estimate. Byte-for-byte identical files (for example, the mirror `.harness/instructions/*` ↔
`harness/project/instructions/*`) stay starting files, but the estimate counts their content once;
the reason for the second copy names the original and requires keeping the copies identical. A Markdown file
enters the package as a table of contents if its estimate is not less than
`context_package_policy.section_index_min_tokens` (20000 by default). `sections` lists the
headings of levels 1–3 (outside fenced code) with `start_line`/`end_line`; the estimate counts only this
table of contents, and the role reads only the line ranges it needs. A file without headings is counted whole.

The package takes the code structure from [Repo Map](../../concepts/repo-map.md) and the decision
cards from the `docs/adr/` directory of the project. When you enable
[project memory](../../concepts/memory.md), it also gets pointers to earlier decisions and lessons. An
agent can also read a finished batch package itself: the [MCP server](../../concepts/mcp.md)
returns it through the `context_package` tool, and the project map through the `repo_map` tool. The
limits of the map and the package are in the [verification settings](../../getting-started/settings/orchestration/verification.md#context).

A Python file enters as a symbol index at the same threshold. It consists of top-level functions,
classes, and class methods; anything nested inside functions and methods is not listed. The rest of the file's code
is covered by the pointers `module header` (before the first definition) and `module code` (between definitions,
after the last one, and blocks such as `if TYPE_CHECKING:`), so the index hides nothing. Symbols hidden by
`repo_map_policy.redact_symbols` stay in the headings as the marker `[REDACTED-SYMBOL]`. The index
applies only if it is cheaper than the file. A file without definitions, with a syntax error, or of another
format is counted whole. If the package does not fit the limit, the heaviest starting files for
which an index can be built are replaced by the index one at a time until the package fits the limit.
An added file cannot be shortened this way: its text already lies in the diff, and the related tests and ADRs stay in the
package whole.

Dependency cards use Repo Map signatures for direct local dependencies. If signatures are absent, the fallback is the first 30 lines of the file. This one-level dependency context is separate from the bounded symbol graph: `symbol_graph_depth` controls graph expansion. If the package does not fit
the token limit even after replacing files with indexes, the build ends with an error and does not silently truncate the package. You may set the legacy `--max-package-size-bytes` as an additional diagnostic,
but it does not replace the token limit.

With `schema_version` 5, a `symbol_graph` node lists its low-confidence references
(`ambiguous-name-ref`) in `ambiguous_references` and `ambiguous_referenced_by`; any other reference
is `unique-name-ref`, and an import is `import`. The package treats a Cargo `manifest` edge (the
root `Cargo.toml` to the workspace member manifests, a package manifest to `src/lib.rs`,
`src/main.rs`, and `[[bin]]`) as an import. A task map built with seeds holds only the seeds and the
files reachable from them, so an unreachable file takes no Repo Map budget. The `map_selection` field records which
policy-allowed files the task map left out and why. Repo Map itself names the reasons `budget` and
`unreachable` in its `omitted` output field: `budget` means a path from the seeds exists but the
file did not fit into `repo_map_policy.max_tokens`, and `unreachable` means no path reaches it from
the seeds. `omitted` is not counted in the map's `estimated_tokens`. The package assigns `no-path`
itself: the file is in Repo Map, but no path reaches it from the starting files within
`symbol_graph_depth`. The list names at most 200 paths; the counts `budget_excluded`,
`unreachable`, and `no_path` are exact. Files that the policy itself excludes are only counted,
never named. The field also keeps the `symbol_graph_depth`, `memory_max_tokens`, `repo_map_tokens`
(the `estimated_tokens` of Repo Map itself), and `package_max_tokens` of the build, so the console
shows two gauges: Repo Map against `repo_map_policy.max_tokens` and `symbol_graph` against the
package budget. `seed_paths` keeps the build's seeds in brief order: the task files first, then the
standard files. `context_package_policy.max_starting_files` (default 30) is a ceiling, not a target,
and the paths over it are recorded in `seeds_truncated`. The `seed_paths` set is part of the package
identity: when the accepted architect report carries `context_seeds`, the developer gets a new
package on the same snapshot, seeded with the literal `commit_plan[].expected_paths` and
`context_seeds.paths`. A package without `map_selection.reasons_version` was recorded before Repo Map
named its reasons: the console shows its `budget_excluded` and `unreachable` counts as "—" rather
than a wrong reason. A version 4 package still reads as before, and the console shows the
confidence of its references as `unknown`.

The package record is immutable, versioned, and hash-verifiable. It is shared within the batch. The same
base/candidate reuses one package ID across the architect, developer, and continuation sessions.
A new package is created only after a new candidate. The coordinator does not reuse a package if
its frozen source from `memory.pointers` changed after registration, became unavailable, or was revoked.
Then the next dispatch registers a new package with current pointers. The old package
stays unchanged for the briefs already issued. The coordinator checks freshness before handoff and does not create a
brief with a stale package. If the new package is not fresh by memory either, the error names the path and the expected and
actual `source_hash`. The remedy suggests `harness memory rebuild .` from the main checkout or
`--no-memory`. The brief passes a compact summary (starting files, related tests, precedents, and pinned
commits). The full diff stays in the package once. The package does not replace the immutable brief and does not
cancel the mandatory self-report, heartbeat, review, or QA.

## See also {#see-also}

- [Context Package and context management](../../concepts/context.md): why the package exists and how it saves the model window.
- [Repo Map](../../concepts/repo-map.md): how the code map selects files and relationships.
- [Project memory](../../concepts/memory.md): which decisions and lessons reach the package pointers.
- [MCP server](../../concepts/mcp.md): how an agent requests context through a tool instead of a brief.
- [Verification](../../getting-started/settings/orchestration/verification.md): the `repo_map_policy` and `context_package_policy` fields.
- [CLI and configuration](../../reference/cli.md): the `harness memory` and `repo-map` commands and the context budget.
