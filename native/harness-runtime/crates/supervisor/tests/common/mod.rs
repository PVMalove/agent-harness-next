//! The shared fixture of the launch and QA tests: a brief whose hook policy is pinned and bound
//! to its approval as `dispatch create` pins it (`hook_policy_sha256`, the configuration snapshot
//! in `orchestration_policy.configuration`, and both digests in the approved transition), and the
//! `TestRepo` of a test repository cut over to the runtime store.

#![allow(
    dead_code,
    reason = "every test crate includes this module and uses only a part of its helpers"
)]

use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use contracts::{PROTOCOL_VERSION, Request};
use rusqlite::Connection;
use serde_json::{Map, Value, json};
use state::approval::Approval;
use state::canonical::{canonical_json, compact_sha256, object_sha256, sha256_hex};
use state::executions::{self, Execution};
use supervisor::hook_policy;

/// The legacy v3 state directory every test repository is cut over from.
pub const FIXTURE: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../state/tests/fixtures/legacy_v3"
);

/// Copy the directory tree `from` to `to`.
pub fn copy_tree(from: &Path, to: &Path) {
    fs::create_dir_all(to).unwrap();
    for entry in fs::read_dir(from).unwrap() {
        let entry = entry.unwrap();
        let target = to.join(entry.file_name());
        if entry.file_type().unwrap().is_dir() {
            copy_tree(&entry.path(), &target);
        } else {
            fs::copy(entry.path(), target).unwrap();
        }
    }
}

/// The `podman info` answer of a rootless Podman 5.4.0, with or without SELinux.
pub fn podman_info(selinux: bool) -> String {
    json!({"host": {"hostname": "podman-host", "serviceIsRemote": false,
                    "security": {"rootless": true, "selinuxEnabled": selinux}},
           "version": {"Version": "5.4.0"}})
    .to_string()
}

/// A request of `operation` with `operation_id` and `payload`, due in 30 seconds.
pub fn request(operation: &str, operation_id: String, payload: Value) -> Request {
    let deadline = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_millis()
        + 30_000;
    Request {
        protocol_version: PROTOCOL_VERSION,
        operation_id,
        operation: operation.to_owned(),
        request_deadline: u64::try_from(deadline).unwrap(),
        batch_id: None,
        dispatch_id: None,
        candidate_sha: None,
        plan_digest: None,
        expected_revision: None,
        fencing_token: None,
        payload: Some(payload),
    }
}

/// Poll `done` until it holds; fail with `what` when it does not hold within `timeout`.
pub fn wait_until(what: &str, timeout: Duration, mut done: impl FnMut() -> bool) {
    let until = Instant::now() + timeout;
    while !done() {
        assert!(Instant::now() < until, "{what} within {timeout:?}");
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// A test repository whose legacy state is cut over to the runtime store, without the QA lane
/// lease and queue of the fixture; the directory is removed at the end.
pub struct TestRepo {
    pub root: PathBuf,
}

impl TestRepo {
    /// The repository `<temp>/<prefix>-<name>-<pid>`, cut over to the store.
    pub fn cut_over(prefix: &str, name: &str) -> Self {
        let root = std::env::temp_dir().join(format!("{prefix}-{name}-{}", std::process::id()));
        let _ = fs::remove_dir_all(&root);
        let state = root.join(".harness/orchestration/state");
        copy_tree(Path::new(FIXTURE), &state);
        let generation = state.join("generations/generation-7a4a6d6e");
        fs::remove_file(generation.join("qa-lane/lease.json")).unwrap();
        fs::remove_file(generation.join("qa-lane/queue/00000000000000000001-dispatch.json"))
            .unwrap();
        state::migrate::run(&root, &approval()).unwrap();
        Self { root }
    }

    /// The same repository with its canonical root.
    #[must_use]
    pub fn canonical(mut self) -> Self {
        self.root = self.root.canonicalize().unwrap();
        self
    }

    pub fn state(&self) -> PathBuf {
        self.root.join(".harness/orchestration/state")
    }

    pub fn store(&self) -> Connection {
        Connection::open(self.state().join("runtime.db")).unwrap()
    }

    /// The stored brief and status of `dispatch`.
    pub fn records(&self, dispatch: &str) -> (Map<String, Value>, Map<String, Value>) {
        let connection = self.store();
        let body = |table: &str| -> Map<String, Value> {
            let text: String = connection
                .query_row(
                    &format!("SELECT body_json FROM {table} WHERE id = ?1"),
                    [dispatch],
                    |row| row.get(0),
                )
                .unwrap();
            serde_json::from_str(&text).unwrap()
        };
        (body("dispatch"), body("dispatch_status"))
    }

    /// Store `brief` and `status` as the records of `dispatch`, the status in `state`.
    pub fn write_records(
        &self,
        dispatch: &str,
        brief: Map<String, Value>,
        status: Map<String, Value>,
        state: &str,
    ) {
        let connection = self.store();
        connection
            .execute(
                "UPDATE dispatch SET body_json = ?2 WHERE id = ?1",
                [dispatch, &Value::Object(brief).to_string()],
            )
            .unwrap();
        connection
            .execute(
                "UPDATE dispatch_status SET state = ?3, body_json = ?2 WHERE id = ?1",
                [dispatch, &Value::Object(status).to_string(), state],
            )
            .unwrap();
    }

    /// Replace the stored brief of `dispatch` by `change` of it.
    pub fn rewrite_brief(&self, dispatch: &str, change: impl FnOnce(&mut Map<String, Value>)) {
        let connection = self.store();
        let (mut brief, _) = executions::dispatch_records(&connection, dispatch)
            .unwrap()
            .unwrap();
        change(&mut brief);
        connection
            .execute(
                "UPDATE dispatch SET body_json = ?2 WHERE id = ?1",
                [dispatch, &Value::Object(brief).to_string()],
            )
            .unwrap();
    }

    /// The operation id of `attempt` of `dispatch` with its stored brief.
    pub fn operation_id(&self, dispatch: &str, attempt: i64) -> String {
        let (brief, _) = executions::dispatch_records(&self.store(), dispatch)
            .unwrap()
            .unwrap();
        sha256_hex(canonical_json(&json!([dispatch, object_sha256(&brief), attempt])).as_bytes())
    }

    /// The execution of `dispatch`, if any.
    pub fn execution(&self, dispatch: &str) -> Option<Execution> {
        executions::of_dispatch(&self.store(), dispatch).unwrap()
    }

    /// The number of stored operations.
    pub fn operations(&self) -> i64 {
        self.store()
            .query_row("SELECT COUNT(*) FROM operations", [], |row| row.get(0))
            .unwrap()
    }
}

impl Drop for TestRepo {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.root);
    }
}

/// The human approval of the cutover of a test repository, as `state::migrate::run` takes it.
pub fn approval() -> Approval {
    Approval {
        approved_by: "human:operator".to_owned(),
        approved_at: "2026-10-27T09:00:00+00:00".to_owned(),
        reason: "cut the test repository over to the runtime store".to_owned(),
    }
}

/// Pin `project_hook_policy`, the `hook_policy` key of the pinned project (`Value::Null` for a
/// project without one), into `brief`, and bind the approval to the result.
pub fn pin_hook_policy(brief: &mut Map<String, Value>, project_hook_policy: &Value) {
    let role = brief.get("role").cloned().unwrap_or(Value::Null);
    let project = if project_hook_policy.is_null() {
        json!({})
    } else {
        json!({"hook_policy": project_hook_policy})
    };
    let policy = hook_policy::normalize(project.get("hook_policy")).unwrap();
    let pinned = hook_policy::sha256(&policy);
    let mut configuration = json!({
        "contract": "systemFields.v1",
        "normalizer": "normalization.v1",
        "config": {},
        "project": project,
        "role": {"name": role},
    });
    let canonical = sha256_hex(canonical_json(&configuration).as_bytes());
    configuration["source_sha256"] = json!(canonical);
    configuration["canonical_sha256"] = json!(canonical);
    let mut orchestration = object(brief, "orchestration_policy");
    orchestration.insert("configuration".to_owned(), configuration);
    brief.insert(
        "orchestration_policy".to_owned(),
        Value::Object(orchestration),
    );
    let mut transition = brief
        .get("transition")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_else(|| transition_of(brief));
    transition.insert("hook_policy_sha256".to_owned(), json!(pinned));
    transition.insert("configuration_sha256".to_owned(), json!(canonical));
    brief.insert("transition".to_owned(), Value::Object(transition));
    brief.insert("hook_policy_sha256".to_owned(), json!(pinned));
    bind_approval(brief);
}

/// The digest of the normalized `project_hook_policy`, as `dispatch create` pins it.
pub fn policy_sha256(project_hook_policy: &Value) -> String {
    hook_policy::sha256(&hook_policy::normalize(Some(project_hook_policy)).unwrap())
}

/// Pin the skill profile `snapshot` into `brief` as `dispatch create` pins it (issue #1316): the
/// snapshot, its digest, the digest in the transition, and the approval bound to the result.
pub fn pin_skill_profile(brief: &mut Map<String, Value>, snapshot: &Value) {
    let pinned = supervisor::skill_profile::sha256(snapshot).unwrap();
    let mut transition = brief
        .get("transition")
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_else(|| transition_of(brief));
    transition.insert("skill_profile_sha256".to_owned(), json!(pinned));
    brief.insert("transition".to_owned(), Value::Object(transition));
    brief.insert("skill_profile".to_owned(), snapshot.clone());
    brief.insert("skill_profile_sha256".to_owned(), json!(pinned));
    bind_approval(brief);
}

/// Bind the approval to the transition `brief` holds now: `transition_digest` and
/// `coordinator_approval.transition_digest`.
pub fn bind_approval(brief: &mut Map<String, Value>) {
    let digest = compact_sha256(&brief["transition"]);
    brief.insert("transition_digest".to_owned(), json!(digest));
    let mut approval = object(brief, "coordinator_approval");
    approval.insert("transition_digest".to_owned(), json!(digest));
    brief.insert("coordinator_approval".to_owned(), Value::Object(approval));
}

fn object(brief: &Map<String, Value>, key: &str) -> Map<String, Value> {
    brief
        .get(key)
        .and_then(Value::as_object)
        .cloned()
        .unwrap_or_default()
}

/// The transition fields every approval binds, for a fixture brief that holds none.
fn transition_of(brief: &Map<String, Value>) -> Map<String, Value> {
    let role = brief.get("role").cloned().unwrap_or(Value::Null);
    json!({
        "batch_id": brief.get("batch_id").cloned().unwrap_or(Value::Null),
        "previous_dispatch_id": null,
        "previous_role": null,
        "reason_category": null,
        "next_role": role,
        "next_action": role,
        "purpose": "work",
        "candidate_sha": null,
        "base_sha": "0".repeat(40),
        "review_scope": [],
        "verification_commands": [],
        "context_package_id": null,
        "required_gates": [],
    })
    .as_object()
    .cloned()
    .unwrap_or_default()
}
