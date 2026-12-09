/* The batch.commits parser accepts the fixture the server collector produced
   (tests/console/test_web_fixture_v4_data.py pins its shape to the collector) and refuses any
   other shape. */
import { describe, expect, test } from "vitest";
import { parseBatchCommits } from "../../harness/console/frontend/src/ws/batchCommits";
import BATCH_COMMITS from "./fixtures/batch-commits.json";

const clone = <T>(value: T): T => JSON.parse(JSON.stringify(value)) as T;

describe("batch.commits", () => {
  test("parses the commits with roles, files, the head and the publication state", () => {
    const parsed = parseBatchCommits(clone(BATCH_COMMITS));
    expect(parsed).not.toBeNull();
    expect(parsed!.commits.map((commit) => commit.head)).toEqual([true, false, false]);
    expect(parsed!.commits.map((commit) => commit.role_source)).toEqual([null, "report_head", "commit_map"]);
    expect(parsed!.uncommitted?.map((file) => file.status)).toEqual(["M", "?"]);
    expect(parsed!.publication.state).toBe("local");
    expect(parsed!.commits.map((commit) => commit.checks[0]!.state)).toEqual(["unknown", "failed", "passed"]);
    expect(parsed!.commits[2]!.checks.map((check) => check.id)).toEqual([
      "tests_before_commit",
      "no_attribution",
      "branch_pattern",
    ]);
  });

  test("refuses a commit whose checks are missing, reordered or in an unknown state", () => {
    const missing = clone(BATCH_COMMITS);
    missing.commits[0]!.checks = missing.commits[0]!.checks.slice(1);
    expect(parseBatchCommits(missing)).toBeNull();
    const reordered = clone(BATCH_COMMITS);
    reordered.commits[0]!.checks.reverse();
    expect(parseBatchCommits(reordered)).toBeNull();
    const state = clone(BATCH_COMMITS);
    state.commits[0]!.checks[1]!.state = "skipped";
    expect(parseBatchCommits(state)).toBeNull();
  });

  test("accepts a log read without a worktree and refuses an unknown source", () => {
    expect(parseBatchCommits({ ...clone(BATCH_COMMITS), source: "branch", uncommitted: null })).not.toBeNull();
    expect(parseBatchCommits({ ...clone(BATCH_COMMITS), source: "remote" })).toBeNull();
    const counts = clone(BATCH_COMMITS);
    (counts.commits[0]!.files[0] as Record<string, unknown>).added = -1;
    expect(parseBatchCommits(counts)).toBeNull();
  });
});
