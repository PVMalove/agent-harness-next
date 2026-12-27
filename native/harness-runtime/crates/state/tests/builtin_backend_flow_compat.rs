//! Compatibility tests for legacy batches and pinned `builtin-backend` flows (#1171).

mod common;

use contracts::{ErrorBody, ErrorCode, PROTOCOL_VERSION, Request};
use serde_json::{Map, Value, json};
use state::canonical::canonical_json;
use state::migrate::run;
use state::read::read;
use state::write::write;

use common::Repo;

const LEGACY_BATCH: &str = "batch-aaaaaaaa-0000-4000-8000-000000000001";
const BUILTIN_BATCH: &str = "batch-bbbbbbbb-0000-4000-8000-000000000002";

fn cut_over(name: &str) -> Repo {
    let repo = Repo::new(name);
    run(&repo.root, &common::approval()).unwrap();
    repo
}

fn request(id: &str, batch: Option<&str>, expected: Option<u64>, mutations: Value) -> Request {
    Request {
        protocol_version: PROTOCOL_VERSION,
        operation_id: id.to_owned(),
        operation: "state.write".to_owned(),
        request_deadline: u64::MAX,
        batch_id: batch.map(str::to_owned),
        dispatch_id: None,
        candidate_sha: None,
        plan_digest: None,
        expected_revision: expected,
        fencing_token: None,
        payload: Some(json!({"mutations": mutations})),
    }
}

fn stored(repo: &Repo, path: &str) -> Option<(Map<String, Value>, u64)> {
    let answer = read(&repo.state(), Some(&json!({"paths": [path]})), None).unwrap();
    let record = answer.records.get(path)?;
    let Value::Object(record) = record.clone() else {
        panic!("a record is an object")
    };
    let revision = answer
        .revisions
        .get(path)
        .and_then(Value::as_u64)
        .unwrap_or(1);
    Some((record, revision))
}

fn code(err: &ErrorBody) -> ErrorCode {
    err.code
}

fn builtin_backend_contract() -> Value {
    json!({
        "schema_version": 1,
        "flow_name": "builtin-backend",
        "flow_source": "builtin",
        "start": "architect",
        "profiles": {},
        "resources": {},
        "stages": {
            "architect": {
                "kind": "role",
                "role": "architect",
                "max_visits": 3,
                "on": {"completed": "developer", "changes_requested": "architect"}
            },
            "developer": {
                "kind": "role",
                "role": "developer",
                "max_visits": 4,
                "on": {"completed": "code-review", "changes_requested": "developer"}
            },
            "code-review": {
                "kind": "role",
                "role": "code-review",
                "max_visits": 4,
                "on": {"completed": "qa", "changes_requested": "developer"}
            },
            "qa": {
                "kind": "role",
                "role": "qa",
                "max_visits": 4,
                "on": {"completed": "publish", "changes_requested": "developer"}
            },
            "publish": {
                "kind": "role",
                "role": "developer",
                "purpose": "publish",
                "on": {"completed": "end"}
            }
        }
    })
}

fn initial_builtin_state() -> Value {
    json!({
        "schema_version": 1,
        "status": "running",
        "current_stage": "qa",
        "visits": {"architect": 1, "developer": 1, "code-review": 1, "qa": 1},
        "stage_retries": {"qa": 1},
        "total_transitions": 3,
        "halt_reason": null,
        "halt_details": null,
        "candidate_commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "delivery_evidence": [
            {"stage_id": "code-review", "candidate_commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}
        ],
        "superseded_delivery_evidence": [
            {"stage_id": "code-review", "candidate_commit": "0000000000000000000000000000000000000000"}
        ],
        "history": [
            {"from_stage": "architect", "outcome": "completed", "target": "developer"}
        ]
    })
}

#[test]
fn legacy_batch_cannot_be_migrated_to_builtin_backend_contract() {
    let repo = cut_over("legacy-no-migrate");
    let path = format!("batches/{LEGACY_BATCH}.json");
    let (legacy, rev) = stored(&repo, &path).unwrap();
    assert!(!legacy.contains_key("flow_contract"));

    // Updating a legacy batch without adding flow_contract succeeds.
    let mut updated_legacy = legacy.clone();
    updated_legacy.insert("note".to_owned(), json!("still legacy"));
    write(
        &repo.state(),
        &request(
            "op-legacy-update",
            Some(LEGACY_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(updated_legacy))
            }]),
        ),
    )
    .unwrap();
    let (_, new_rev) = stored(&repo, &path).unwrap();

    // Attaching builtin-backend flow_contract to an existing legacy batch fails.
    let mut migrated = legacy;
    migrated.insert("flow_contract".to_owned(), builtin_backend_contract());
    migrated.insert("flow_state".to_owned(), initial_builtin_state());
    let err = write(
        &repo.state(),
        &request(
            "op-legacy-migrate",
            Some(LEGACY_BATCH),
            Some(new_rev),
            json!([{
                "op": "replace",
                "path": path,
                "expected_revision": new_rev,
                "content": canonical_json(&Value::Object(migrated))
            }]),
        ),
    )
    .unwrap_err();
    assert_eq!(code(&err), ErrorCode::InvariantViolation);
}

#[test]
fn builtin_backend_batch_enforces_immutable_contract_and_monotonic_flow_state() {
    let repo = cut_over("builtin-backend-compat");
    let (template, _) = stored(&repo, &format!("batches/{LEGACY_BATCH}.json")).unwrap();
    let mut batch = template;
    batch.insert("batch_id".to_owned(), json!(BUILTIN_BATCH));
    batch.insert("flow_contract".to_owned(), builtin_backend_contract());
    batch.insert("flow_state".to_owned(), initial_builtin_state());
    let batch_path = format!("batches/{BUILTIN_BATCH}.json");
    let plan_path = format!("plans/{BUILTIN_BATCH}.json");
    let mut plan = json!({
        "batch_id": BUILTIN_BATCH,
        "ticket": batch["ticket"],
        "branch": batch["branch"],
        "worktree": batch["worktree"],
        "allowed_paths": batch["allowed_paths"],
        "definition_of_done": batch["definition_of_done"],
        "base_commit": batch["base_commit"],
        "goal": batch.get("goal").cloned().unwrap_or_else(|| json!("")),
        "flow_contract": builtin_backend_contract(),
    });
    if let Some(obj) = plan.as_object_mut() {
        for field in [
            "integration_ref",
            "prohibited_changes",
            "developer_verification_commands",
            "review_verification_commands",
            "verification_commands",
            "required_gates",
            "dependencies",
            "approval_policy",
            "communication_policy",
        ] {
            if let Some(v) = batch.get(field) {
                obj.insert(field.to_owned(), v.clone());
            }
        }
    }
    write(
        &repo.state(),
        &request(
            "op-create-builtin",
            Some(BUILTIN_BATCH),
            None,
            json!([
                {"op": "create", "path": plan_path, "content": canonical_json(&plan)},
                {"op": "create", "path": batch_path, "content": canonical_json(&Value::Object(batch.clone()))}
            ]),
        ),
    )
    .unwrap();
    let (_, rev) = stored(&repo, &batch_path).unwrap();

    // Removing flow_contract is rejected.
    let mut removed = batch.clone();
    removed.remove("flow_contract");
    let err = write(
        &repo.state(),
        &request(
            "op-remove-contract",
            Some(BUILTIN_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": batch_path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(removed))
            }]),
        ),
    )
    .unwrap_err();
    assert_eq!(code(&err), ErrorCode::InvariantViolation);

    // Altering flow_contract is rejected.
    let mut altered = batch.clone();
    let mut altered_contract = builtin_backend_contract();
    altered_contract["flow_source"] = json!("project");
    altered.insert("flow_contract".to_owned(), altered_contract);
    let err = write(
        &repo.state(),
        &request(
            "op-alter-contract",
            Some(BUILTIN_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": batch_path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(altered))
            }]),
        ),
    )
    .unwrap_err();
    assert_eq!(code(&err), ErrorCode::InvariantViolation);

    // Decreasing visits is rejected.
    let mut bad_visits = batch.clone();
    let mut st = initial_builtin_state();
    st["visits"]["qa"] = json!(0);
    bad_visits.insert("flow_state".to_owned(), st);
    let err = write(
        &repo.state(),
        &request(
            "op-bad-visits",
            Some(BUILTIN_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": batch_path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(bad_visits))
            }]),
        ),
    )
    .unwrap_err();
    assert_eq!(code(&err), ErrorCode::InvariantViolation);

    // Decreasing stage_retries is rejected.
    let mut bad_retries = batch.clone();
    let mut st = initial_builtin_state();
    st["stage_retries"]["qa"] = json!(0);
    bad_retries.insert("flow_state".to_owned(), st);
    let err = write(
        &repo.state(),
        &request(
            "op-bad-retries",
            Some(BUILTIN_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": batch_path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(bad_retries))
            }]),
        ),
    )
    .unwrap_err();
    assert_eq!(code(&err), ErrorCode::InvariantViolation);

    // Truncating append-only history is rejected.
    let mut bad_history = batch.clone();
    let mut st = initial_builtin_state();
    st["history"] = json!([]);
    bad_history.insert("flow_state".to_owned(), st);
    let err = write(
        &repo.state(),
        &request(
            "op-bad-history",
            Some(BUILTIN_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": batch_path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(bad_history))
            }]),
        ),
    )
    .unwrap_err();
    assert_eq!(code(&err), ErrorCode::InvariantViolation);

    // Valid rewind-style update keeping contract immutable and counters monotonic succeeds.
    let mut valid_next = batch;
    let mut st = initial_builtin_state();
    st["current_stage"] = json!("developer");
    st["visits"]["developer"] = json!(2);
    st["stage_retries"]["qa"] = json!(1);
    st["total_transitions"] = json!(4);
    st["history"] = json!([
        {"from_stage": "architect", "outcome": "completed", "target": "developer"},
        {"from_stage": "qa", "outcome": "rewind", "target": "developer"}
    ]);
    st["superseded_delivery_evidence"] = json!([
        {"stage_id": "code-review", "candidate_commit": "0000000000000000000000000000000000000000"},
        {"stage_id": "code-review", "candidate_commit": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}
    ]);
    st["delivery_evidence"] = json!([]);
    valid_next.insert("flow_state".to_owned(), st);
    let ok = write(
        &repo.state(),
        &request(
            "op-valid-rewind",
            Some(BUILTIN_BATCH),
            Some(rev),
            json!([{
                "op": "replace",
                "path": batch_path,
                "expected_revision": rev,
                "content": canonical_json(&Value::Object(valid_next))
            }]),
        ),
    );
    assert!(ok.is_ok(), "valid monotonic rewind should pass: {ok:?}");
}
