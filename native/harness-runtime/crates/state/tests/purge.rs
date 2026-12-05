//! The purge of one batch marked `deleting` (ADR 0048): the function the background loop of the
//! runtime calls.

mod common;

use contracts::{ErrorCode, PROTOCOL_VERSION, Request};
use rusqlite::Connection;
use serde_json::{Value, json};
use state::canonical::canonical_json;
use state::migrate::run;
use state::purge::{PURGE_REASON, purge_batch};
use state::read::read;
use state::write::write;

use common::Repo;

const BATCH: &str = "batch-aaaaaaaa-0000-4000-8000-000000000001";
const SECOND: &str = "dispatch-22222222-0000-4000-8000-000000000002";

fn cut_over(name: &str) -> Repo {
    let repo = Repo::new(name);
    run(&repo.root, &common::approval()).unwrap();
    repo
}

/// Replace the record at `path` with its `state` set to `state`.
fn set_state(repo: &Repo, id: &str, path: &str, state: &str) {
    let answer = read(&repo.state(), Some(&json!({"paths": [path]})), None).unwrap();
    let Value::Object(mut record) = answer.records[path].clone() else {
        panic!("a record is an object")
    };
    record.insert("state".to_owned(), json!(state));
    let request = Request {
        protocol_version: PROTOCOL_VERSION,
        operation_id: id.to_owned(),
        operation: "state.write".to_owned(),
        request_deadline: u64::MAX,
        batch_id: Some(BATCH.to_owned()),
        dispatch_id: None,
        candidate_sha: None,
        plan_digest: None,
        expected_revision: None,
        fencing_token: None,
        payload: Some(json!({"mutations": [{
            "op": "replace", "path": path,
            "content": canonical_json(&Value::Object(record)),
            "expected_revision": answer.revisions[path],
        }]})),
    };
    write(&repo.state(), &request).unwrap();
}

fn mark_deleting(repo: &Repo) {
    let batch = format!("batches/{BATCH}.json");
    set_state(
        repo,
        "op-settle",
        &format!("dispatch-status/{SECOND}.json"),
        "blocked",
    );
    set_state(repo, "op-complete", &batch, "completed");
    set_state(repo, "op-mark-delete", &batch, "deleting");
}

fn rows_of_batch(repo: &Repo) -> i64 {
    Connection::open(repo.state().join("runtime.db"))
        .unwrap()
        .query_row(
            "SELECT (SELECT COUNT(*) FROM batch WHERE id = ?1)
                  + (SELECT COUNT(*) FROM plan WHERE id = ?1)
                  + (SELECT COUNT(*) FROM dispatch WHERE batch_id = ?1)
                  + (SELECT COUNT(*) FROM dispatch_status)",
            [BATCH],
            |row| row.get(0),
        )
        .unwrap()
}

#[test]
fn purging_a_deleting_batch_deletes_every_row_of_it_in_one_request() {
    let repo = cut_over("purge-one");
    mark_deleting(&repo);

    let written = purge_batch(&repo.state(), BATCH).unwrap();

    assert_eq!(rows_of_batch(&repo), 0);
    assert_eq!(written.touched.len(), 7, "{:?}", written.touched);
    let reason: String = Connection::open(repo.state().join("runtime.db"))
        .unwrap()
        .query_row(
            "SELECT json_extract(details_json, '$.reason') FROM audit ORDER BY seq DESC LIMIT 1",
            [],
            |row| row.get(0),
        )
        .unwrap();
    assert_eq!(reason, PURGE_REASON);
    let answer = state::validate::validate(&repo.state(), true).unwrap();
    assert_eq!(answer["valid"], json!(true), "{answer}");
}

#[test]
fn purging_a_batch_that_is_not_deleting_is_refused_and_deletes_nothing() {
    let repo = cut_over("purge-active");
    let rows_before = rows_of_batch(&repo);

    let error = purge_batch(&repo.state(), BATCH).unwrap_err();

    assert_eq!(error.code, ErrorCode::InvariantViolation);
    assert_eq!(rows_of_batch(&repo), rows_before);
}

#[test]
fn purging_a_batch_the_store_does_not_hold_is_not_found() {
    let repo = cut_over("purge-missing");
    mark_deleting(&repo);
    purge_batch(&repo.state(), BATCH).unwrap();

    let error = purge_batch(&repo.state(), BATCH).unwrap_err();

    assert_eq!(error.code, ErrorCode::NotFound);
}
