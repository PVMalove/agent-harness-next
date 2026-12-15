//! The repair of a store imported before human approval became mandatory (#970): `check`
//! diagnoses it, `run` restores the approval, and a repair that stops at any step finishes on a
//! repeat with the same approval. The tests make a pre-#826 store the way an older runtime left
//! it: the `legacy-import` anchor and `AUTHORITY.json` without the three approval fields.

mod common;

use std::fs;
use std::path::Path;

use contracts::{ErrorCode, PROTOCOL_VERSION, Request};
use rusqlite::Connection;
use serde_json::{Value, json};
use state::approval::Approval;
use state::audit::{GENESIS_CHAIN, chain_sha256, record_sha256};
use state::canonical::canonical_json;
use state::error::Error;
use state::import_approval::{INTENT, check, ensure_no_pending, run};
use state::write::write;

use common::Repo;

const APPROVAL_FIELDS: [&str; 3] = ["approved_by", "approved_at", "reason"];
/// The variable that tells the child process which repository its failing repair runs on.
const CHILD_REPO: &str = "HARNESS_IMPORT_APPROVAL_TEST_REPO";
const CHILD_TEST: &str = "child_runs_a_repair_that_fails_at_its_step";

fn repair_approval() -> Approval {
    Approval {
        approved_by: "human:operator".to_owned(),
        approved_at: "2026-10-28T09:00:00+00:00".to_owned(),
        reason: "accept the pre-826 import retrospectively".to_owned(),
    }
}

fn other_approval() -> Approval {
    Approval {
        approved_by: "human:auditor".to_owned(),
        ..repair_approval()
    }
}

fn store(repo: &Repo) -> Connection {
    Connection::open(repo.state().join("runtime.db")).unwrap()
}

/// Remove the approval from the anchor and recompute every record and link after it, drop the
/// checkpoint, and write `AUTHORITY.json` without the approval: a store as a pre-#826 import left
/// it.
fn make_pre_826(repo: &Repo) {
    let connection = store(repo);
    let rows: Vec<(i64, String, String, String)> = connection
        .prepare("SELECT seq, at, action, details_json FROM audit ORDER BY seq")
        .unwrap()
        .query_map([], |row| {
            Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?))
        })
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap();
    let mut prev = GENESIS_CHAIN.to_owned();
    for (seq, at, action, details) in rows {
        let mut details: Value = serde_json::from_str(&details).unwrap();
        if seq == 1 {
            for key in APPROVAL_FIELDS {
                details.as_object_mut().unwrap().remove(key);
            }
        }
        let record = record_sha256(&at, &action, &details);
        let chain = chain_sha256(&prev, &record);
        connection
            .execute(
                "UPDATE audit SET details_json = ?1, record_sha256 = ?2, prev_chain_sha256 = ?3,
                                  chain_sha256 = ?4 WHERE seq = ?5",
                rusqlite::params![details.to_string(), record, prev, chain, seq],
            )
            .unwrap();
        prev = chain;
    }
    connection
        .execute("DELETE FROM audit_checkpoint", [])
        .unwrap();
    drop(connection);
    let path = repo.state().join("AUTHORITY.json");
    let mut marker: Value = serde_json::from_slice(&fs::read(&path).unwrap()).unwrap();
    for key in APPROVAL_FIELDS {
        marker.as_object_mut().unwrap().remove(key);
    }
    fs::write(&path, canonical_json(&marker)).unwrap();
}

fn pre_826_store(name: &str) -> Repo {
    let repo = Repo::new(name);
    state::migrate::run(&repo.root, &common::approval()).unwrap();
    make_pre_826(&repo);
    repo
}

/// The bytes of the store and its authority marker.
fn files(repo: &Repo) -> (Vec<u8>, Vec<u8>) {
    (
        fs::read(repo.state().join("runtime.db")).unwrap(),
        fs::read(repo.state().join("AUTHORITY.json")).unwrap(),
    )
}

/// The audit chain as rows: what a repair rewrites.
fn chain(repo: &Repo) -> Vec<(i64, String, String)> {
    store(repo)
        .prepare("SELECT seq, details_json, chain_sha256 FROM audit ORDER BY seq")
        .unwrap()
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))
        .unwrap()
        .collect::<Result<_, _>>()
        .unwrap()
}

fn refusal(error: &Error) -> ErrorCode {
    match error {
        Error::Refused { code, .. } => *code,
        other => panic!("not a refusal: {other:?}"),
    }
}

fn intent_exists(repo: &Repo) -> bool {
    repo.state().join(INTENT).exists()
}

fn assert_repaired(repo: &Repo, approval: &Approval) {
    let valid = check(&repo.root).unwrap();
    assert_eq!(valid["valid"], json!(true), "{valid}");
    assert!(!intent_exists(repo));
    let (action, details): (String, String) = store(repo)
        .query_row(
            "SELECT action, details_json FROM audit ORDER BY seq DESC LIMIT 1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .unwrap();
    assert_eq!(action, "import-approval-repair");
    let details: Value = serde_json::from_str(&details).unwrap();
    assert_eq!(details["approved_by"], json!(approval.approved_by));
    let marker: Value =
        serde_json::from_slice(&fs::read(repo.state().join("AUTHORITY.json")).unwrap()).unwrap();
    assert_eq!(marker["approved_by"], json!(approval.approved_by));
    assert_eq!(marker["reason"], json!(approval.reason));
}

#[test]
fn a_pre_826_store_fails_its_check_and_the_check_changes_nothing() {
    let repo = pre_826_store("check");
    let before = files(&repo);

    let error = check(&repo.root).unwrap_err();

    assert_eq!(refusal(&error), ErrorCode::ApprovalMismatch);
    assert_eq!(files(&repo), before);
}

#[test]
fn a_repair_restores_the_approval_once() {
    let repo = pre_826_store("repair");
    let approval = repair_approval();

    let repaired = run(&repo.root, &approval).unwrap();

    assert_eq!(repaired["repaired"], json!(true), "{repaired}");
    assert_repaired(&repo, &approval);
    let again = run(&repo.root, &approval).unwrap();
    assert_eq!(again["repaired"], json!(false), "{again}");
    assert_eq!(again["already_repaired"], json!(true), "{again}");
}

#[test]
fn a_held_qa_lease_refuses_the_repair_and_nothing_changes() {
    let repo = Repo::new("lease-held");
    state::migrate::run(&repo.root, &common::approval()).unwrap();
    let acquire = Request {
        protocol_version: PROTOCOL_VERSION,
        operation_id: "op-acquire".to_owned(),
        operation: "state.write".to_owned(),
        request_deadline: u64::MAX,
        batch_id: None,
        dispatch_id: None,
        candidate_sha: None,
        plan_digest: None,
        expected_revision: None,
        fencing_token: None,
        payload: Some(json!({"mutations": [{
            "op": "lease_acquire", "path": "qa-lane/lease.json",
            "lease": {"owner_kind": "dispatch", "owner_id": "dispatch-held", "ttl_seconds": 300},
        }]})),
    };
    write(&repo.state(), &acquire).unwrap();
    make_pre_826(&repo);
    let before = files(&repo);

    let error = run(&repo.root, &repair_approval()).unwrap_err();

    assert_eq!(refusal(&error), ErrorCode::LeaseHeld);
    assert_eq!(files(&repo), before);
    assert!(!intent_exists(&repo));
    assert!(!repo.state().join("import-approval-backups").exists());
}

/// The entry of the child process: a repair of the repository the parent names, which the test
/// hook stops at the step the parent names. Without the variable, the test does nothing.
#[test]
fn child_runs_a_repair_that_fails_at_its_step() {
    let Ok(root) = std::env::var(CHILD_REPO) else {
        return;
    };
    let result = run(Path::new(&root), &repair_approval());
    assert!(
        result.is_err(),
        "the repair passed its failing step: {result:?}"
    );
}

/// Run the repair of `repo` in a child process of this test binary that fails at `step`: the
/// test hook is process-wide, and the parent must repeat the repair without it.
fn fail_repair_at(repo: &Repo, step: &str) {
    let status = std::process::Command::new(std::env::current_exe().unwrap())
        .args(["--exact", CHILD_TEST, "--test-threads=1"])
        .env("HARNESS_RUNTIME_TEST_FAIL_AT", step)
        .env(CHILD_REPO, &repo.root)
        .status()
        .unwrap();
    assert!(status.success(), "the child of {step} failed");
}

#[test]
fn a_repair_that_stops_before_its_intent_changes_nothing_and_runs_again() {
    let repo = pre_826_store("fail-backup");
    let marker = files(&repo).1;
    let rows = chain(&repo);

    fail_repair_at(&repo, "approval-backup");

    assert!(!intent_exists(&repo));
    assert_eq!(files(&repo).1, marker);
    assert_eq!(chain(&repo), rows);
    assert_eq!(
        refusal(&check(&repo.root).unwrap_err()),
        ErrorCode::ApprovalMismatch
    );
    let approval = repair_approval();
    assert_eq!(run(&repo.root, &approval).unwrap()["repaired"], json!(true));
    assert_repaired(&repo, &approval);
}

#[test]
fn a_repair_that_stops_after_its_intent_finishes_only_with_the_same_approval() {
    for step in [
        "approval-intent",
        "approval-install",
        "approval-installed",
        "approval-authority",
    ] {
        let repo = pre_826_store(step);

        fail_repair_at(&repo, step);

        assert!(intent_exists(&repo), "{step}");
        assert_eq!(
            refusal(&ensure_no_pending(&repo.state()).unwrap_err()),
            ErrorCode::ApprovalMismatch,
            "{step}"
        );
        assert_eq!(
            refusal(&check(&repo.root).unwrap_err()),
            ErrorCode::ApprovalMismatch,
            "{step}"
        );
        let stopped = files(&repo);
        assert_eq!(
            refusal(&run(&repo.root, &other_approval()).unwrap_err()),
            ErrorCode::ApprovalMismatch,
            "{step}"
        );
        assert_eq!(files(&repo), stopped, "{step}");
        assert!(intent_exists(&repo), "{step}");

        let approval = repair_approval();
        let finished = run(&repo.root, &approval).unwrap();

        assert_eq!(finished["repaired"], json!(true), "{step}: {finished}");
        assert_repaired(&repo, &approval);
    }
}
