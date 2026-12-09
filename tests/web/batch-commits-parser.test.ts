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
  });

  test("accepts a log read without a worktree and refuses an unknown source", () => {
    expect(parseBatchCommits({ ...clone(BATCH_COMMITS), source: "branch", uncommitted: null })).not.toBeNull();
    expect(parseBatchCommits({ ...clone(BATCH_COMMITS), source: "remote" })).toBeNull();
    const counts = clone(BATCH_COMMITS);
    (counts.commits[0]!.files[0] as Record<string, unknown>).added = -1;
    expect(parseBatchCommits(counts)).toBeNull();
  });
});
