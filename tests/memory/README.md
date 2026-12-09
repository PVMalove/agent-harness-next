# Golden retrieval evaluation

`golden_tickets.json` labels 20 closed GitHub issues in this repository. Queries paraphrase the
actual goal and acceptance criteria; labels point to the existing ADR or glossary that provides
the corresponding architectural context. URLs and terminal states record the selection provenance.
The guide's PR numbers #340 and #368 were replaced by their closed issues #339 and #359. #462 was
excluded because its actual subject is private-term hook parsing, not glossary terminology.
Some broad guide labels were corrected: #345 concerns storage (ADR 0006), #359 cleanup (ADR 0006),
#421 the implementation QA gate (ADR 0005), and #394 health-report behavior (`CONTEXT.md`).

The initial one-source labels omitted useful supplementary context. The corrected relevance sets
cover the unchanged goals and DoD across the whole corpus: e.g. shared-index work also uses the
storage ADR, console update/cleanup uses the delivery/storage ADRs, and Context Package/report
work uses their glossary contracts. Every label has a `source_evidence` excerpt copied exactly
from the source and a ticket-specific explanation of its relevance. Labels describe useful
architectural context; they do not claim that every source alone answers the entire ticket.

`baseline_fts5.json` records an offline run over the 10 tracked ADRs, their template, and `CONTEXT.md`, copied
unchanged into an isolated repository with the same explicit ADR/glossary policy used by
`test_build.configure`. Task archives, tracker snapshots, generated runtime state and source code
are excluded. Source and dataset SHA-256 hashes pin the measurement; the report includes every
query's ranked top-5 paths and search status. The evaluation uses raw FTS5 candidates, not the
token-limited interactive search output. Recall is a ticket-level hit rate, not document-level
recall for a multi-label relevance set. Noise is a macro-average over the returned top-5 window.

Measured FTS5 with the corrected labels: recall@1/@3/@5 **0.95**, noise **0.61**.
The default quality gate **passes** its unchanged 0.60 recall@5 floor and 0.70 noise ceiling.
The reproducibility test checks the complete report and CLI exit code 0 on that real corpus.

Since #1311 the measured corpus is pinned in `fixtures/current-corpus.json`: the tests and
`scripts/memory_vector_worker.py` read the sources from that snapshot, not from the live
`CONTEXT.md` and ADRs, so editing the glossary or an ADR no longer breaks `scripts/verify.py`.
Re-evaluate explicitly with one command:

```bash
python scripts/memory_baseline.py refresh   # pin the live sources and rewrite the baseline
python scripts/memory_baseline.py --check   # list sources whose live bytes left the snapshot
```

`refresh` copies the live sources into the snapshot, moves any original bytes the initial
baseline still needs into `fixtures/initial-corpus.json`, re-runs the FTS5 evaluation and, when the
hashes or the report changed, writes them to `baseline_fts5.json` with the next `version`. It
refuses to record a corpus that fails the quality gate: a retrieval regression still fails the
test and is fixed in the code. The version notes below describe the manual re-evaluations made
before this command existed.

`baseline_fts5_initial.json` preserves the original single-label measurement byte-for-byte:
recall@1 **0.70**, recall@3 **0.75**, recall@5 **0.85**, noise **0.83**, FAIL.
The historical test reconstructs that dataset, verifies its original SHA-256, reproduces the
entire old report and confirms that both baselines index the same sources and that only archived
sources differ. Version 2 was an **annotation correction, not a retrieval-engine improvement**:
queries, source bytes, FTS5, top-5 window and thresholds were identical to the initial measurement.
Version 3 explicitly re-evaluates the corpus after #662 changes `CONTEXT.md` and ADR 0003.
The aggregate retrieval metrics remain unchanged, but the ranked paths of several queries differ
from version 2 because the indexed documents changed. `fixtures/initial-corpus.json` preserves the two original
source documents for historical reproduction; `baseline_fts5_initial.json` is unchanged.
#555 changes `CONTEXT.md` and ADR 0005 and re-evaluates the corpus explicitly. The aggregate
metrics and hits are unchanged; only the order inside the top-5 window of queries 345, 402 and 422
differs. `fixtures/initial-corpus.json` now also keeps the original ADR 0005 bytes, so
`baseline_fts5_initial.json` stays unchanged.
Version 4 re-evaluates the corpus after #716 changes `CONTEXT.md`, ADR 0003 and ADR 0006, and
the merged corpus together with the #555 changes. Recall and hits are unchanged; noise rises to
0.61 because ADR 0008 replaces the expected ADR 0001 in the top-5 window of query 426, and the
order inside the window of several other queries differs. `fixtures/initial-corpus.json` also
keeps the original ADR 0006 bytes, so `baseline_fts5_initial.json` stays unchanged.
#635 adds the container executor term to `CONTEXT.md` and re-evaluates the corpus explicitly.
Only that source hash changes: the aggregate metrics and every query's ranked paths are identical
to the revision above.
#786 changes `CONTEXT.md` and ADR 0003 and #788 re-evaluates the corpus explicitly. Recall and hits
are unchanged; the mean noise ratio rises from 0.60 to 0.61 because ADR 0008 replaces ADR 0001 in
the top-5 window of query 426 (noise 0.6 to 0.8), and the ranked paths of queries 165, 422 and 423
differ without changing their noise. `fixtures/initial-corpus.json` already keeps the original bytes of both
documents, so `baseline_fts5_initial.json` stays unchanged.
#789 imports #635 into Harness Next and re-evaluates the merged `CONTEXT.md` explicitly: only its
source hash changes, and the report is identical to the #788 revision.
Version 5 imports `integration/console-redesign` into Harness Next and re-evaluates the merged
`CONTEXT.md`, ADR 0003 and ADR 0006 explicitly. Recall (0.95) and noise (0.61) are unchanged, and the
gate passes; `baseline_fts5_initial.json` stays unchanged.
#863 adds the Web Console and Console Server terms to `CONTEXT.md` and re-evaluates the corpus
explicitly. Recall (0.95), noise (0.61) and the gate are unchanged; only the `CONTEXT.md` hash and the
order of the retrieved paths of query 339 differ. `baseline_fts5_initial.json` stays unchanged.
Issue #978 moves the public docs under `site/docs` and renames the repository; only the `CONTEXT.md`
source hash changes, and the report is identical to the revision above.
`baseline_fts5_initial.json` stays unchanged.
Version 7 re-evaluates the corpus after #685 adds the configuration normalization, runtime store and
confirmed boundary terms to `CONTEXT.md`. Recall (0.95) and noise (0.61) are unchanged and the gate
passes; only `CONTEXT.md` and ADR 0003 swap places inside the top-5 window of query 339.
Version 8 merges the Web Console and runtime reliability corpora for PR #892, including the
external developer test-author route (#971) and canonical configuration/recovery terms (#685).
The explicit re-evaluation keeps recall at 0.95 and measures noise at 0.61; the gate passes.
The dataset, labels, engine, windows and thresholds are unchanged, as is the initial baseline.
Version 9 (#1061) re-evaluates the corpus after `a7d6c65` and `cf188dd` change `CONTEXT.md` on
`integration/web-console`. Only the `CONTEXT.md` source hash changes: recall@1/@3/@5 stay at 0.95,
noise stays at 0.61, all 20 query results are identical to version 8 and the gate passes.
`baseline_fts5_initial.json` stays unchanged. From #1061 on, the light CI job runs this test for
any pull request that changes, removes or renames `CONTEXT.md` or `docs/adr/*.md`, so a stale
hash fails there.
Version 10 (#1142) re-evaluates the corpus after the ADR audit edits ADR 0003, 0004, 0005, 0009
and 0010. Recall@1/@3/@5 stay at 0.95, noise stays at 0.61 and the gate passes; per-query recall
and noise are unchanged, and only the ranked top-5 paths of queries 345, 394, 422, 423 and 459 change.
`fixtures/initial-corpus.json` now also keeps the original bytes of ADR 0004, 0009 and 0010, so
`baseline_fts5_initial.json` stays unchanged.
Version 11 (#1150) re-evaluates the changed `CONTEXT.md` and ADR 0005: all query results,
recall (0.95), noise (0.61), and the passing gate remain unchanged.
Version 13 (#1205) re-evaluates `CONTEXT.md` after epic publication moves out of `/to-spec`: only
the `CONTEXT.md` source hash changes, and the report is identical to the revision above.
Version 14 (#1208) re-evaluates `CONTEXT.md` after `/publish-epic` joins the engineering-suite
additions and owns the epic integration branch; only the source hash changes and the report is
identical to version 13.
Version 15 (#1199) re-evaluates `CONTEXT.md` and ADR 0004 after the role and ChangeImpact updates.
The report, including the per-query rankings, is identical to version 14.
Version 16 (#1251) re-evaluates `CONTEXT.md` after #1250 points its agent-guide links at
`harness/project/instructions/`; only the source hash changes and the report is identical to
version 15.
#1251 also renames the former suite to `engineering-suite` in the archived sources of
`fixtures/initial-corpus.json` (`CONTEXT.md`, ADR 0001 and ADR 0003). Their hashes in
`baseline_fts5_initial.json` are re-pinned; the initial report, measured with its original labels,
is unchanged and still fails the gate.
On `integration/skill-profiles`, #1312 re-evaluated `CONTEXT.md` after `b3ba27f4` added the skill
profile terms, as its own version 17; only the source hash changed and the report was identical to
version 16. The merge of `master` into that branch (#1401) replaces it: `refresh` pins the merged
`CONTEXT.md` as version 19, and its report is identical to version 18 of `master`.
`baseline_fts5_initial.json` stays unchanged.
Vector comparisons must use the same reviewed
multi-label dataset and corpus as the active FTS5 baseline; never compare across label revisions.

Reproduce the baseline without enabling memory in this checkout:

```bash
.harness/.venv/bin/python -m pytest -q tests/memory/test_eval.py -k baseline
```

The test creates and builds a disposable ADR/glossary corpus, then evaluates it.
It verifies hashes and the complete baseline report;
it never rewrites the baseline. Corpus/query edits require an explicit reviewed re-evaluation.
Preserve this FTS5 measurement when comparing a vector model, thresholds or source quotas.

For a separately configured repository with an existing index:

```bash
python harness/bin/harness.py memory eval <repo> --dataset tests/memory/golden_tickets.json --json
```

The command returns 1 on a quality failure and 0 on success. Omit `--json` for text metrics.
Missing, corrupt, incompatible or disabled memory also fails and exposes the per-query status.
