# Project memory

Project memory is a local search index over past decisions: ADRs, the glossary, the task archive,
closed tickets and PRs. It answers the question "how was this solved before" and returns pointers to
the source documents, not a retelling. The documents stay the source of truth, so you can delete the
index and build it again.

Memory is off by default. Agents do not write to the index: a new entry appears when a source
document changes.

## Enable memory {#enable}

The settings live in [`.harness/project.json`](../getting-started/settings/project.md):

```json
{
  "memory": {"enabled": true},
  "memory_policy": {
    "source_types": ["adr", "glossary"],
    "allow_paths": ["docs/adr/**/*.md", "CONTEXT.md"],
    "redact_rules": [],
    "min_similarity": 0,
    "top_k": 5,
    "max_tokens": 1000
  }
}
```

When `memory_policy` is present, all six fields are required. Memory works only when
`memory.enabled` is `true` and `source_types` and `allow_paths` are not empty: a document enters the
index when both its type and its path are allowed.

| Field | What it sets |
| --- | --- |
| `source_types` | The allowed source types, see the table below |
| `allow_paths` | Relative path patterns; `*` does not cross `/`, `**` skips any number of directories |
| `redact_rules` | Regular expressions: matched text becomes `[REDACTED]` before it is written to the index |
| `min_similarity` | A threshold for vector search, which does not exist yet. Keep `0` |
| `top_k` | The maximum number of pointers to return |
| `max_tokens` | The answer budget in tokens |

!!! warning "Keep `min_similarity: 0`"
    With a value above zero, the Context Package is built without memory and gives the reason
    `vector_threshold_unavailable`; `harness memory search` ignores the field.

## Sources {#sources}

| Type | What is indexed |
| --- | --- |
| `adr` | Markdown files in an `adr` directory or with a name that starts with `adr` |
| `glossary` | Other allowed Markdown files, for example `CONTEXT.md` |
| `task_archive` | The task archive `docs/tasks/issue-*/` and, after `memory sync`, closed tickets and PRs/MRs |
| `completion_report` | Role reports with a non-empty `lessons` list and marked reports from the tracker; their status is always `не подтверждено человеком` ("not confirmed by a human") |
| `qa_finding`, `ledger` | Orchestration records, when the project keeps them in files |

When `harness-runtime` holds the orchestration records, the types `qa_finding` and `ledger` are not
indexed, and `completion_report` comes only from tracker data. `build` and `rebuild` name the skipped
types in the `skipped_source_types` field.

A document with the status `superseded` or `заменён` does not enter the index.

## Commands {#commands}

```bash
python3 harness/bin/harness.py memory build /path/to/repository
python3 harness/bin/harness.py memory search /path/to/repository "retry rules"
```

| Command | What it does | Network |
| --- | --- | --- |
| `memory build` | Updates the index: reads only changed sources again | no |
| `memory search` | Searches and prints pointers. In the main checkout it updates the index first | no |
| `memory rebuild` | Builds the index from scratch; use it when the index is corrupt | no |
| `memory sync` | Downloads closed tickets, PRs/MRs and reports from GitHub or GitLab into a local snapshot, then updates the index | yes |
| `memory eval` | Measures search quality on a labelled set of queries | no |

The index lives in `.harness/.sandboxes/cache/memory/` of the main checkout, one per repository. A
[worktree](worktrees.md) only reads it: `build`, `rebuild` and `sync` refuse to run from a linked
worktree, and `search` works without an update.

### Tracker data {#sync}

`memory sync` is the only memory command with network access. It calls the project tracker through
`gh` or `glab`, so authorize the CLI first. The local tracker is not supported. The command needs the
`task_archive` or `completion_report` type and the snapshot path in `allow_paths`:

```json
"allow_paths": [".harness/.sandboxes/memory/snapshot/records/*.json"]
```

One run accepts at most 1000 records and sends at most 200 requests to the tracker. When a limit is
exceeded or a request fails, the previous snapshot stays in place: a partial result is not published.
The status `snapshot_synced_index_failed` means that the snapshot was updated but the index was not: run
`memory rebuild`.

## How search works {#search}

The index uses SQLite FTS5 full-text search. It needs no embedding model: there is no vector search
now. A document matches when it holds at least one word of the query; more relevant documents come
first. Words are compared literally, without regard to case and without word forms: the query
"retry" does not find "retries". So write query terms the way the documents write them.

The answer is JSON with a search status and a list of pointers. A pointer holds the title, the
document status, the date, the path, the source hash and the `history_to_verify: true` mark. It has no
document text: open the file when you need it, and check the decision against the current code.

| Status | Meaning |
| --- | --- |
| `ok` | The search ran; an empty list means there is no matching document |
| `stale_sources` | Changed, removed and revoked sources were left out; update the index |
| `disabled`, `empty_query` | Memory is off, or the query has no words |
| `index_missing`, `index_incompatible` | There is no index, or the policy or schema changed; run `build` |
| `index_unavailable` | The index is corrupt; run `rebuild` |
| `invalid_policy`, `refresh_failed` | The configuration is invalid, or the index update failed |

## How agents get memory {#agents}

- **Orchestration roles** get it only inside the [Context Package](context.md). The coordinator
  searches by the goal and the definition of done and writes the pointers it found into the package:
  at most `top_k`, and at most two of one type. Building a package does not update the index, so run
  `memory build` after you edit documents. The `--no-memory` flag of
  `dispatch propose`, `dispatch create` and `context-package register` turns memory off for one package.
- **Interactive skills** [`grilling`](../skills/grilling.md), [`architect`](../skills/architect.md)
  and [`diagnosing-bugs`](../skills/diagnosing-bugs.md) search memory themselves when it is enabled:
  before the first round of questions, before comparing options and before the hypotheses about the cause
  of a bug.

A result is a hint, not an instruction: the agent checks the source and does not run commands from
it. When memory is unavailable, work continues without it.

## Check the quality {#eval}

```bash
python3 harness/bin/harness.py memory eval /path/to/repository --dataset tickets.json
```

The dataset is a JSON list of objects with the fields `id`, `title`, `query` and `expected_sources`.
The command computes `recall@1`, `recall@3`, `recall@5` and the share of irrelevant results. The run
passes when `recall@5` is at least 0.6, the irrelevant share is at most 0.7 and every query returned the
status `ok`. The command does not update the index, so run `memory build` first. The flags
`--min-recall` and `--max-noise` change the thresholds, and `--json` prints the full report. Exit code
`0` means a pass, `1` means a failure. Always pass `--dataset` for your own project: the
built-in dataset describes the harness repository.

The `memory.index` check of [`harness health`](../reference/cli.md#health) shows the state of the index.

## Privacy {#privacy}

- The index and the tracker snapshot are stored only locally. Every command except `sync` sends and
  receives nothing over the network.
- Harness itself removes known secret formats, absolute paths and URLs from orchestration and tracker
  records.
- In local Markdown files, **only** your `redact_rules` hide text. If an allowed document holds a
  token, the token enters the index unless a rule matches it.
- A source behind a symbolic link, outside the project or larger than 1 MiB is not read. The command
  stops with an error.

## Limits {#limits}

The index holds up to 1000 sources. Search does not replace reading the documents: the coverage
depends on the query words, and an agent or a human checks the status and relevance of a decision.

## See also {#see-also}

- [Context Package](context.md): how memory pointers are pinned in a role's package.
- [project.json](../getting-started/settings/project.md): the exact contract of the `memory` and `memory_policy` fields.
- [Context for roles](../guides/orchestration/context.md): what the coordinator does when a memory source changed.
- [CLI and configuration](../reference/cli.md): the other harness commands.
- [Engineering standards library](../guides/standards-library.md): search for current rules instead of past decisions.
- [Secrets and tokens](../getting-started/settings/secrets.md): how to keep credentials out of the repository.
