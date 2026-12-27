//! The worker container of a docker brief, supervised with a scripted Podman (ADR 0022,
//! section 4): launch from the stored brief, receipt, exit with logs and teardown, the exit
//! stored before the removal and a removal repeated after a crash, the deadline stop, an
//! unfinished launch rolled back, and the refusals of step 1 that write nothing. Every engine
//! command is `podman`, the engine of the plan and of the `executions` row.
#![cfg(target_os = "linux")]

mod common;

use std::fs;
use std::ops::Deref;
use std::os::unix::fs::PermissionsExt;
use std::panic::{AssertUnwindSafe, catch_unwind};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use common::TestRepo;
use contracts::{ErrorCode, ExecutionState, FailureDomain, Request};
use engine::{Answer, Engine, Kind, Run, Scripted};
use rusqlite::Connection;
use serde_json::{Map, Value, json};
use state::canonical::{canonical_json, compact_sha256, sha256_hex};
use state::executions::{self, Execution};
use supervisor::Supervisor;

const DISPATCH: &str = "dispatch-11111111-0000-4000-8000-000000000001";
const WORKER_TAG: &str = "harness-worker:local";
const WORKER_PIN: &str = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const WORKER_ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

fn inspected(status: &str, execution: &str, repository: &Path) -> Answer {
    Answer::success(
        json!({"Id": WORKER_ID, "Name": format!("/harness-{DISPATCH}"),
               "State": {"Status": status, "ExitCode": 3, "FinishedAt": "2026-10-28T10:00:00Z",
                         "OOMKilled": false},
               "Config": {"Labels": {"harness.dispatch": DISPATCH,
                                     "harness.repository": repository,
                                     "harness.execution": execution}}})
        .to_string(),
    )
}

struct Repo {
    repo: TestRepo,
    git_common: PathBuf,
    engine: Arc<Scripted>,
}

impl Deref for Repo {
    type Target = TestRepo;

    fn deref(&self) -> &TestRepo {
        &self.repo
    }
}

impl Repo {
    fn new(name: &str, timeout: i64) -> Self {
        let repo = TestRepo::cut_over("hr-container", name).canonical();
        let root = repo.root.clone();
        for dir in [".git", "worktree", ".harness/.sandboxes/artifacts"] {
            fs::create_dir_all(root.join(dir)).unwrap();
        }
        let git_common = root.join(".git");
        let path = move |rel: &str| root.join(rel).to_str().unwrap().to_owned();
        let plan = json!({
            "mode": "sandbox", "network": {"hosts": []}, "runtime_extension": "docker",
            "container": {"engine": "podman", "worker_image": WORKER_TAG},
            "requirements": [
                {"resource": "checkout", "path": path("worktree"), "access": "write"},
                {"resource": "git_common", "path": path(".git"), "access": "read"},
                {"resource": "shared_storage", "path": path(".harness"), "access": "read"},
                {"resource": "artifacts", "path": path(".harness/.sandboxes/artifacts"), "access": "write"},
            ],
            "plan_digest": "d".repeat(64),
        });
        let (mut brief, mut status) = repo.records(DISPATCH);
        brief.insert("resolved_transport".to_owned(), json!("external"));
        brief.insert(
            "execution".to_owned(),
            json!({"supervisor": "harness-runtime", "timeout_seconds": timeout,
                   "stop_grace_seconds": 5, "poll_interval_seconds": 1}),
        );
        brief.insert("runtime_access".to_owned(), plan);
        brief.insert(
            "runtime_images".to_owned(),
            json!({"worker": WORKER_PIN, "proxy": null}),
        );
        common::pin_hook_policy(&mut brief, &pinned_policy());
        status.insert(
            "launch".to_owned(),
            json!({"argv": ["/work/adapter.sh", "dispatch"], "cwd": path("worktree")}),
        );
        repo.write_records(DISPATCH, brief, status, "dispatched");
        let engine = Arc::new(Scripted::new(Kind::Podman));
        let bin = "podman";
        engine
            .answer(&[bin, "info"], Answer::success(common::podman_info(true)))
            .answer(
                &[bin, "image", "inspect", "--format", "{{.Id}}", WORKER_TAG],
                Answer::success(WORKER_PIN.trim_start_matches("sha256:")),
            )
            .answer(&[bin, "create"], Answer::success(WORKER_ID))
            .answer(&[bin, "start"], Answer::success(WORKER_ID))
            .answer(&[bin, "rm"], Answer::success(WORKER_ID))
            .attach(
                &[bin, "logs"],
                Run::finish("worker out\n", "worker err\n", 0),
            );
        Self {
            repo,
            git_common,
            engine,
        }
    }

    fn supervisor(&self, runtime: Vec<PathBuf>) -> Arc<Supervisor> {
        self.supervisor_on(runtime, Arc::clone(&self.engine) as Arc<dyn Engine>)
    }

    fn supervisor_on(&self, runtime: Vec<PathBuf>, engine: Arc<dyn Engine>) -> Arc<Supervisor> {
        Arc::new(
            Supervisor::new(Some(self.state()))
                .with_runtime(Some(self.git_common.clone()), runtime)
                .with_engines(Arc::new(move |kind| {
                    assert_eq!(kind, Kind::Podman);
                    Arc::clone(&engine)
                })),
        )
    }

    /// The engine shows the worker of the execution `id` exited, and lists it.
    fn exited_worker(&self, id: &str) {
        self.engine
            .answer(
                &["podman", "container", "inspect", "--format"],
                inspected("exited", id, &self.git_common),
            )
            .answer(&["podman", "ps"], Answer::success(WORKER_ID))
            .answer(&["podman", "network", "ls"], Answer::success(""))
            .answer(
                &["podman", "container", "inspect", WORKER_ID],
                Answer::success(
                    json!([{"Id": WORKER_ID, "Name": format!("/harness-{DISPATCH}"),
                            "State": {"Status": "exited"},
                            "Config": {"Labels": {"harness.dispatch": DISPATCH,
                                                  "harness.repository": self.git_common,
                                                  "harness.execution": id}}}])
                    .to_string(),
                ),
            );
    }

    /// What the runtime recorded about the removal of the objects of the execution `id`.
    fn teardown(&self, id: &str) -> Value {
        let path = self
            .state()
            .join("executions")
            .join(id)
            .join("teardown.json");
        serde_json::from_str(&fs::read_to_string(path).unwrap()).unwrap()
    }

    fn operation_id(&self) -> String {
        self.repo.operation_id(DISPATCH, 1)
    }

    fn request(&self, operation: &str, operation_id: String, payload: Value) -> Request {
        common::request(operation, operation_id, payload)
    }

    fn launch(&self, supervisor: &Arc<Supervisor>) -> Result<Value, contracts::ErrorBody> {
        supervisor.launch(&self.request(
            "execution.launch",
            self.operation_id(),
            json!({"dispatch_id": DISPATCH}),
        ))
    }

    fn execution(&self) -> Option<Execution> {
        self.repo.execution(DISPATCH)
    }

    /// Replace the stored brief of the dispatch by `change` of it.
    fn rewrite_brief(&self, change: impl FnOnce(&mut Map<String, Value>)) {
        self.repo.rewrite_brief(DISPATCH, change);
    }

    /// A launch refused with `approval_mismatch` of `binding` that wrote nothing and asked no
    /// engine.
    fn assert_hook_policy_refused(&self, supervisor: &Arc<Supervisor>, binding: &str) {
        let refused = self.launch(supervisor).unwrap_err();

        assert_eq!(refused.code, ErrorCode::ApprovalMismatch, "{refused:?}");
        assert_eq!(refused.domain, FailureDomain::Policy);
        assert!(!refused.retryable);
        assert_eq!(refused.facts["binding"], binding, "{refused:?}");
        assert!(
            refused.remedy.ends_with("nothing was written"),
            "{refused:?}"
        );
        assert!(self.execution().is_none());
        assert_eq!(self.operations(), 0);
        assert!(self.engine.calls().is_empty(), "{:?}", self.engine.calls());
    }

    fn wait_for(&self, supervisor: &Arc<Supervisor>, state: ExecutionState) -> Execution {
        let until = Instant::now() + Duration::from_secs(20);
        loop {
            supervisor.reconcile_all();
            let execution = self.execution().unwrap();
            if execution.state == state || Instant::now() > until {
                assert_eq!(execution.state, state, "{execution:?}");
                return execution;
            }
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    fn only_podman(&self) {
        for argv in self.engine.calls() {
            assert_eq!(argv[0], "podman", "{argv:?}");
            assert!(!argv.iter().any(|part| part == "volume"), "{argv:?}");
        }
    }
}

/// The `hook_policy` of the project the fixture brief was approved with.
fn pinned_policy() -> Value {
    json!({"profile": "standard", "escalations": [{"paths": ["src/*"], "profile": "strict"}]})
}

/// Pin `sha256` as the hook policy digest of the brief and its transition, and bind the approval
/// to the result: every binding holds except the digest of the pinned snapshot policy.
fn repin(brief: &mut Map<String, Value>, sha256: &str) {
    brief.insert("hook_policy_sha256".to_owned(), json!(sha256));
    brief["transition"]["hook_policy_sha256"] = json!(sha256);
    common::bind_approval(brief);
}

#[test]
fn a_hook_policy_digest_its_pinned_snapshot_does_not_hash_to_is_refused_before_any_write() {
    let repo = Repo::new("hook-mismatch", 3600);
    let other = common::policy_sha256(&json!({"profile": "strict"}));
    repo.rewrite_brief(|brief| repin(brief, &other));
    let supervisor = repo.supervisor(Vec::new());

    repo.assert_hook_policy_refused(
        &supervisor,
        "orchestration_policy.configuration.project.hook_policy",
    );
}

#[test]
fn a_substituted_skill_profile_snapshot_is_refused_before_any_write() {
    let repo = Repo::new("skill-profile-mismatch", 3600);
    let snapshot = json!({"name": "lean", "skills": [{"name": "tdd", "sha256": "a".repeat(64)}]});
    repo.rewrite_brief(|brief| {
        common::pin_skill_profile(brief, &snapshot);
        brief["skill_profile"]["skills"][0]["sha256"] = json!("b".repeat(64));
    });
    let supervisor = repo.supervisor(Vec::new());

    repo.assert_hook_policy_refused(&supervisor, "skill_profile");
}

#[test]
fn a_hook_policy_binding_changed_without_a_new_approval_is_refused_before_any_write() {
    let repo = Repo::new("hook-rebound", 3600);
    let supervisor = repo.supervisor(Vec::new());
    let other = common::policy_sha256(&json!({"profile": "strict"}));

    repo.rewrite_brief(|brief| {
        brief.insert("hook_policy_sha256".to_owned(), json!(other));
    });
    repo.assert_hook_policy_refused(&supervisor, "transition.hook_policy_sha256");

    repo.rewrite_brief(|brief| brief["transition"]["hook_policy_sha256"] = json!(other));
    repo.assert_hook_policy_refused(&supervisor, "transition_digest");

    repo.rewrite_brief(|brief| {
        let digest = compact_sha256(&brief["transition"]);
        brief.insert("transition_digest".to_owned(), json!(digest));
    });
    repo.assert_hook_policy_refused(&supervisor, "coordinator_approval.transition_digest");

    repo.rewrite_brief(|brief| {
        brief.insert("hook_policy_sha256".to_owned(), json!("A".repeat(64)));
    });
    repo.assert_hook_policy_refused(&supervisor, "hook_policy_sha256");
}

#[test]
fn a_pinned_configuration_changed_without_a_new_approval_is_refused_before_any_write() {
    let repo = Repo::new("hook-snapshot", 3600);
    let supervisor = repo.supervisor(Vec::new());

    repo.rewrite_brief(|brief| {
        brief["orchestration_policy"]["configuration"]["project"]["hook_policy"] =
            json!({"profile": "minimal"});
    });
    repo.assert_hook_policy_refused(
        &supervisor,
        "orchestration_policy.configuration.canonical_sha256",
    );

    repo.rewrite_brief(|brief| {
        let configuration = &mut brief["orchestration_policy"]["configuration"];
        let mut body = configuration.as_object().unwrap().clone();
        body.remove("source_sha256");
        body.remove("canonical_sha256");
        configuration["canonical_sha256"] =
            json!(sha256_hex(canonical_json(&Value::Object(body)).as_bytes()));
    });
    repo.assert_hook_policy_refused(&supervisor, "transition.configuration_sha256");
}

#[test]
fn a_live_project_json_written_after_approval_neither_blocks_nor_rescues_a_launch() {
    let repo = Repo::new("hook-live", 3600);
    let live = json!({"profile": "strict"});
    fs::create_dir_all(repo.root.join(".harness")).unwrap();
    fs::write(
        repo.root.join(".harness/project.json"),
        json!({"hook_policy": live}).to_string(),
    )
    .unwrap();
    let supervisor = repo.supervisor(Vec::new());
    let (approved, _) = executions::dispatch_records(&repo.store(), DISPATCH)
        .unwrap()
        .unwrap();

    repo.rewrite_brief(|brief| repin(brief, &common::policy_sha256(&live)));
    repo.assert_hook_policy_refused(
        &supervisor,
        "orchestration_policy.configuration.project.hook_policy",
    );

    repo.rewrite_brief(|brief| *brief = approved);
    let receipt = repo.launch(&supervisor).unwrap();
    assert_eq!(receipt["container_id"], WORKER_ID);
}

#[test]
fn a_docker_brief_launches_its_worker_with_podman_and_records_the_container() {
    let repo = Repo::new("launch", 3600);
    let supervisor = repo.supervisor(Vec::new());

    let receipt = repo.launch(&supervisor).unwrap();

    assert_eq!(receipt["container_id"], WORKER_ID);
    assert_eq!(receipt["engine"], "podman");
    let execution = repo.execution().unwrap();
    assert_eq!(
        (
            execution.state,
            execution.kind.as_str(),
            execution.engine.as_deref()
        ),
        (ExecutionState::Running, "container", Some("podman"))
    );
    assert_eq!(execution.container_id.as_deref(), Some(WORKER_ID));
    let create = repo
        .engine
        .calls()
        .into_iter()
        .find(|argv| argv[1] == "create")
        .unwrap();
    let joined = create.join(" ");
    for part in [
        "--userns=keep-id --security-opt label=disable",
        &format!("harness.execution={}", execution.id),
        &format!("harness.repository={}", repo.git_common.display()),
        "--entrypoint /work/adapter.sh",
    ] {
        assert!(joined.contains(part), "{part} not in {joined}");
    }
    repo.only_podman();
    // A repeat answers the stored receipt and never launches again.
    repo.engine.clear();
    assert_eq!(repo.launch(&supervisor).unwrap(), receipt);
    assert!(!repo.engine.calls().iter().any(|argv| argv[1] == "create"));
}

#[test]
fn an_exited_worker_leaves_its_logs_and_exit_and_its_objects_are_removed() {
    let repo = Repo::new("exit", 3600);
    let supervisor = repo.supervisor(Vec::new());
    repo.launch(&supervisor).unwrap();
    let id = repo.execution().unwrap().id;
    repo.exited_worker(&id);

    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);

    let exit = exited.exit.unwrap();
    assert_eq!(exit["exit_code"], 3);
    let teardown = repo.teardown(&id);
    assert_eq!(teardown["complete"], true, "{teardown}");
    assert_eq!(
        teardown["removed"],
        json!([format!("container harness-{DISPATCH}")])
    );
    assert!(exited.lease_released_at.is_some());
    let logs = repo.state().join("executions").join(&id);
    assert_eq!(
        fs::read_to_string(logs.join("stdout.log")).unwrap(),
        "worker out\n"
    );
    assert_eq!(
        fs::read_to_string(logs.join("stderr.log")).unwrap(),
        "worker err\n"
    );
    assert!(repo.engine.calls().contains(&vec![
        "podman".to_owned(),
        "rm".to_owned(),
        WORKER_ID.to_owned()
    ]));
    repo.only_podman();
}

#[test]
fn a_running_worker_has_a_fresh_snapshot_of_its_logs_at_every_reconcile() {
    let repo = Repo::new("live-logs", 3600);
    let supervisor = repo.supervisor(Vec::new());
    repo.launch(&supervisor).unwrap();
    let id = repo.execution().unwrap().id;
    repo.engine.answer(
        &["podman", "container", "inspect", "--format"],
        inspected("running", &id, &repo.git_common),
    );
    let logs = repo.state().join("executions").join(&id);

    supervisor.reconcile_all();

    assert_eq!(repo.execution().unwrap().state, ExecutionState::Running);
    assert_eq!(
        fs::read_to_string(logs.join("stdout.log")).unwrap(),
        "worker out\n"
    );
    // The next snapshot replaces the file: the engine answers the whole stream every time.
    repo.engine.attach(
        &["podman", "logs"],
        Run::finish("worker out\nmore\n", "", 0),
    );
    supervisor.reconcile_all();

    assert_eq!(
        fs::read_to_string(logs.join("stdout.log")).unwrap(),
        "worker out\nmore\n"
    );
    let names: Vec<String> = fs::read_dir(&logs)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    assert!(
        !names.iter().any(|name| name.ends_with(".partial")),
        "{names:?}"
    );
    assert!(!repo.engine.calls().iter().any(|argv| argv[1] == "rm"));
}

/// A runtime that dies at its first `rm`; every `rm` first notes the execution as stored then.
struct CrashAtRemoval {
    scripted: Arc<Scripted>,
    store: PathBuf,
    crash: AtomicBool,
    at_removal: Mutex<Vec<Option<Execution>>>,
}

impl CrashAtRemoval {
    fn new(repo: &Repo, crash: bool) -> Arc<Self> {
        Arc::new(Self {
            scripted: Arc::clone(&repo.engine),
            store: repo.state().join("runtime.db"),
            crash: AtomicBool::new(crash),
            at_removal: Mutex::new(Vec::new()),
        })
    }

    fn removals(&self) -> Vec<Option<Execution>> {
        self.at_removal.lock().unwrap().clone()
    }
}

impl Engine for CrashAtRemoval {
    fn kind(&self) -> Kind {
        self.scripted.kind()
    }

    fn run(&self, argv: &[String], timeout: Duration) -> Answer {
        if argv.get(1).map(String::as_str) == Some("rm") {
            let store = Connection::open(&self.store).unwrap();
            let stored = executions::of_dispatch(&store, DISPATCH).unwrap();
            self.at_removal.lock().unwrap().push(stored);
            assert!(
                !self.crash.swap(false, Ordering::SeqCst),
                "the runtime dies before its first removal"
            );
        }
        self.scripted.run(argv, timeout)
    }
}

#[test]
fn an_exit_is_stored_before_the_removal_and_a_restarted_runtime_repeats_the_removal() {
    let repo = Repo::new("exit-first", 3600);
    repo.launch(&repo.supervisor(Vec::new())).unwrap();
    let id = repo.execution().unwrap().id;
    repo.exited_worker(&id);
    let engine = CrashAtRemoval::new(&repo, true);
    let crashing = repo.supervisor_on(Vec::new(), Arc::clone(&engine) as Arc<dyn Engine>);

    let died = catch_unwind(AssertUnwindSafe(|| crashing.reconcile_all()));

    assert!(died.is_err(), "the runtime died at its first removal");
    let removals = engine.removals();
    let stored = removals[0].as_ref().unwrap();
    assert_eq!(
        stored.state,
        ExecutionState::Exited,
        "the exit is stored before any object is removed"
    );
    let exit = stored.exit.clone().unwrap();
    assert_eq!(
        (
            &exit["exit_code"],
            &exit["finished_at"],
            &exit["oom_killed"]
        ),
        (&json!(3), &json!("2026-10-28T10:00:00Z"), &json!(false))
    );

    let restarted = repo.supervisor_on(Vec::new(), Arc::clone(&engine) as Arc<dyn Engine>);
    restarted.reconcile_all();

    let after = repo.execution().unwrap();
    assert_eq!(after.state, ExecutionState::Exited);
    assert_eq!(
        after.exit,
        Some(exit),
        "the exit evidence survives the crash"
    );
    assert_eq!(engine.removals().len(), 2, "the removal is repeated");
    let teardown = repo.teardown(&id);
    assert_eq!(teardown["complete"], true, "{teardown}");
    assert_eq!(
        teardown["removed"],
        json!([format!("container harness-{DISPATCH}")])
    );
    // A complete removal is not repeated.
    restarted.reconcile_all();
    assert_eq!(engine.removals().len(), 2);
    repo.only_podman();
}

#[test]
fn a_worker_past_its_deadline_is_stopped_with_its_grace_then_killed() {
    let repo = Repo::new("deadline", 3600);
    let probe = CrashAtRemoval::new(&repo, false);
    let supervisor = repo.supervisor_on(Vec::new(), Arc::clone(&probe) as Arc<dyn Engine>);
    repo.launch(&supervisor).unwrap();
    let id = repo.execution().unwrap().id;
    repo.exited_worker(&id);
    repo.engine
        .answer(
            &["podman", "container", "inspect", "--format"],
            inspected("running", &id, &repo.git_common),
        )
        .answer(&["podman", "stop"], Answer::success(WORKER_ID));
    let engine = Arc::clone(&repo.engine);
    let git_common = repo.git_common.clone();
    let stopped_id = id.clone();
    // The deadline has passed: the next reconcile stops the worker, without waiting for it.
    repo.store()
        .execute(
            "UPDATE executions SET execution_deadline = '2000-01-01T00:00:00+00:00' WHERE id = ?1",
            [&id],
        )
        .unwrap();
    // The kill ends the worker: the next inspect shows it exited.
    std::thread::spawn(move || {
        let until = Instant::now() + Duration::from_secs(20);
        while Instant::now() < until {
            if engine.calls().iter().any(|argv| argv[1] == "kill") {
                engine.answer(
                    &["podman", "container", "inspect", "--format"],
                    inspected("exited", &stopped_id, &git_common),
                );
                return;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
    });
    repo.engine
        .answer(&["podman", "kill"], Answer::success(WORKER_ID));

    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);

    assert_eq!(exited.exit.unwrap()["stopped_by"], "deadline");
    let calls = repo.engine.calls();
    assert!(calls.contains(&vec![
        "podman".to_owned(),
        "stop".to_owned(),
        "--time".to_owned(),
        "5".to_owned(),
        WORKER_ID.to_owned()
    ]));
    assert!(calls.contains(&vec![
        "podman".to_owned(),
        "kill".to_owned(),
        WORKER_ID.to_owned()
    ]));
    // The removal follows the stored exit.
    let until = Instant::now() + Duration::from_secs(20);
    while probe.removals().is_empty() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(10));
    }
    let stored = probe.removals()[0].clone().unwrap();
    assert_eq!(stored.state, ExecutionState::Exited);
    assert_eq!(stored.exit.unwrap()["stopped_by"], "deadline");
    repo.only_podman();
}

#[test]
fn a_worker_with_foreign_labels_makes_the_execution_unknown_and_nothing_is_touched() {
    let repo = Repo::new("foreign", 3600);
    let supervisor = repo.supervisor(Vec::new());
    repo.launch(&supervisor).unwrap();
    repo.engine.answer(
        &["podman", "container", "inspect", "--format"],
        inspected("exited", "another-execution", &repo.git_common),
    );
    repo.engine.clear();

    repo.wait_for(&supervisor, ExecutionState::Unknown);

    assert!(
        !repo
            .engine
            .calls()
            .iter()
            .any(|argv| ["rm", "logs", "stop", "kill"].contains(&argv[1].as_str()))
    );
}

#[test]
fn a_failed_start_rolls_back_newest_first_and_the_execution_is_lost_for_good() {
    let repo = Repo::new("failed", 3600);
    let supervisor = repo.supervisor(Vec::new());
    repo.engine
        .answer(&["podman", "start"], Answer::failure("cannot start"));

    let refused = repo.launch(&supervisor).unwrap_err();

    assert_eq!(refused.code, ErrorCode::EngineUnavailable);
    assert_eq!(repo.execution().unwrap().state, ExecutionState::Lost);
    assert_eq!(
        repo.engine.calls().last().unwrap(),
        &vec![
            "podman".to_owned(),
            "rm".to_owned(),
            "--force".to_owned(),
            format!("harness-{DISPATCH}")
        ]
    );
    repo.engine.clear();
    assert_eq!(
        repo.launch(&supervisor).unwrap_err().code,
        ErrorCode::EngineUnavailable
    );
    assert!(
        repo.engine.calls().is_empty(),
        "a lost launch is never repeated"
    );
}

#[test]
fn the_fallback_runtime_directory_never_denies_the_mandatory_plan_roots() {
    let repo = Repo::new("fallback", 3600);
    // The runtime without XDG_RUNTIME_DIR (ADR 0021, section 2): outside every repository.
    let dir = PathBuf::from(format!("/tmp/harness-{}", nix::unistd::getuid().as_raw()));
    let supervisor = repo.supervisor(
        [
            "",
            "0123456789abcdef.sock",
            "0123456789abcdef.token",
            "0123456789abcdef.lock",
        ]
        .into_iter()
        .map(|name| dir.join(name))
        .collect(),
    );

    let receipt = repo.launch(&supervisor).unwrap();

    assert_eq!(receipt["container_id"], WORKER_ID);
    assert!(repo.engine.calls().iter().any(|argv| argv[1] == "create"));
}

#[test]
fn a_mount_of_the_runtime_or_a_changed_image_is_refused_before_any_write() {
    let repo = Repo::new("refused", 3600);
    // The runtime's own socket would lie under the storage root of the plan.
    let socket = repo
        .root
        .join(".harness/orchestration/state/runtime/x.sock");
    let supervisor = repo.supervisor(vec![socket]);

    let refused = repo.launch(&supervisor).unwrap_err();

    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");
    assert!(
        repo.engine.calls().is_empty(),
        "the engine is not asked before the policy"
    );
    assert!(repo.execution().is_none());

    let supervisor = repo.supervisor(Vec::new());
    repo.engine.answer(
        &[
            "podman", "image", "inspect", "--format", "{{.Id}}", WORKER_TAG,
        ],
        Answer::success("c".repeat(64)),
    );
    let refused = repo.launch(&supervisor).unwrap_err();
    assert_eq!(refused.code, ErrorCode::ApprovalMismatch, "{refused:?}");
    assert!(repo.execution().is_none());
    assert!(!repo.engine.calls().iter().any(|argv| argv[1] == "create"));
}

#[test]
fn a_missing_plan_root_and_a_protected_root_are_refused_with_their_own_remedies() {
    let repo = Repo::new("remedies", 3600);
    // Like .harness/.sandboxes/scratch before `harness install`.
    let artifacts = repo.root.join(".harness/.sandboxes/artifacts");
    fs::remove_dir(&artifacts).unwrap();

    let missing = repo.launch(&repo.supervisor(Vec::new())).unwrap_err();

    assert_eq!(missing.code, ErrorCode::PolicyDenied, "{missing:?}");
    assert!(missing.message.contains("does not exist"), "{missing:?}");
    assert!(
        missing.remedy.contains(artifacts.to_str().unwrap())
            && missing.remedy.contains("harness install"),
        "the remedy names the missing path: {missing:?}"
    );
    assert!(!missing.remedy.contains("XDG_RUNTIME_DIR"), "{missing:?}");

    fs::create_dir_all(&artifacts).unwrap();
    let socket = repo
        .root
        .join(".harness/orchestration/state/runtime/x.sock");
    let exposed = repo.launch(&repo.supervisor(vec![socket])).unwrap_err();

    assert_eq!(exposed.code, ErrorCode::PolicyDenied, "{exposed:?}");
    assert!(exposed.remedy.contains("XDG_RUNTIME_DIR"), "{exposed:?}");
    assert!(!exposed.remedy.contains("harness install"), "{exposed:?}");
    assert!(repo.engine.calls().is_empty());
    assert!(repo.execution().is_none());
}

#[test]
fn container_observe_reports_the_engine_facts_and_denies_a_protected_root() {
    let repo = Repo::new("observe", 3600);
    let supervisor = repo.supervisor(Vec::new());
    let (brief, _) = executions::dispatch_records(&repo.store(), DISPATCH)
        .unwrap()
        .unwrap();
    let plan = brief["runtime_access"].clone();

    let observed = supervisor
        .container_observe(&repo.request(
            "container.observe",
            "obs-1".to_owned(),
            json!({"plan": plan}),
        ))
        .unwrap();

    assert_eq!(observed["engine"], "podman");
    assert_eq!(observed["engine_mode"], "rootless");
    assert_eq!(observed["selinux"], true);
    assert_eq!(observed["worker_image_id"], WORKER_PIN);
    assert_eq!(observed["blockers"], json!([]));

    let mut denied = plan.clone();
    denied["requirements"][0]["path"] = json!("/run/podman");
    repo.engine.clear();
    let refused = supervisor
        .container_observe(&repo.request(
            "container.observe",
            "obs-2".to_owned(),
            json!({"plan": denied}),
        ))
        .unwrap_err();
    assert_eq!(refused.code, ErrorCode::PolicyDenied);
    assert!(repo.engine.calls().is_empty());
}

#[test]
fn crash_mid_container_launch_recovers_orphaned_objects_via_saga_steps() {
    let repo = Repo::new("crash-mid-launch", 3600);
    // Add an egress host so launch creates internal network, egress network, sidecar, and worker.
    repo.rewrite_brief(|brief| {
        brief["runtime_access"]["network"]["hosts"] = json!(["api.example.com"]);
        brief["runtime_access"]["container"]["proxy_image"] = json!("harness-proxy:local");
        brief["runtime_images"]["proxy"] = json!(WORKER_PIN);
        common::bind_approval(brief);
    });
    repo.engine
        .answer(
            &[
                "podman",
                "image",
                "inspect",
                "--format",
                "{{.Id}}",
                "harness-proxy:local",
            ],
            Answer::success(WORKER_PIN.trim_start_matches("sha256:")),
        )
        .answer(&["podman", "network", "create"], Answer::success("net-id"))
        .answer(&["podman", "network", "connect"], Answer::success(""))
        .answer(&["podman", "network", "rm"], Answer::success(""))
        .answer(&["podman", "ps"], Answer::success(""))
        .answer(&["podman", "network", "ls"], Answer::success(""));

    let crashing_engine = Arc::new(DiesAt {
        scripted: Arc::clone(&repo.engine),
        verb: "start",
        armed: AtomicBool::new(true),
    });
    let crashing = repo.supervisor_on(Vec::new(), Arc::clone(&crashing_engine) as Arc<dyn Engine>);

    let crashed = catch_unwind(AssertUnwindSafe(|| repo.launch(&crashing)));
    assert!(crashed.is_err(), "simulated crash must unwind launch");

    let exec = repo.execution().expect("intent execution persisted");
    assert_eq!(exec.state, ExecutionState::Launching);
    assert!(exec.container_id.is_none());
    let before_audit: i64 = repo
        .store()
        .query_row("SELECT COUNT(*) FROM audit", [], |r| r.get(0))
        .unwrap();

    // Verify saga_steps persisted the attempted network + egress + sidecar before crash.
    let replay_before = executions::replay(&repo.store(), &exec.id).unwrap();
    assert!(
        replay_before
            .steps
            .iter()
            .any(|s| s.step_name == "create_network"),
        "{replay_before:?}"
    );
    assert!(
        replay_before
            .steps
            .iter()
            .any(|s| s.step_name == "start_sidecar"),
        "{replay_before:?}"
    );

    // Restarted supervisor reconciles, tears down orphaned objects newest first, and compensates.
    repo.engine.clear();
    let restarted = repo.supervisor(Vec::new());
    restarted.reconcile_all();

    let after = repo.execution().unwrap();
    assert_eq!(after.state, ExecutionState::Lost);
    let calls = repo.engine.calls();
    assert!(
        calls.contains(&vec![
            "podman".to_owned(),
            "rm".to_owned(),
            "--force".to_owned(),
            format!("harness-{DISPATCH}-proxy"),
        ]),
        "{calls:?}"
    );
    assert!(
        calls.contains(&vec![
            "podman".to_owned(),
            "network".to_owned(),
            "rm".to_owned(),
            format!("harness-{DISPATCH}-egress-net"),
        ]),
        "{calls:?}"
    );
    assert!(
        calls.contains(&vec![
            "podman".to_owned(),
            "network".to_owned(),
            "rm".to_owned(),
            format!("harness-{DISPATCH}-net"),
        ]),
        "{calls:?}"
    );

    let replay_after = executions::replay(&repo.store(), &exec.id).unwrap();
    for step in &replay_after.steps {
        if matches!(
            step.step_name.as_str(),
            "create_network" | "start_sidecar" | "start_worker"
        ) {
            assert_eq!(step.state, state::saga::StepState::Compensated, "{step:?}");
        }
    }
    assert!(
        replay_after
            .steps
            .iter()
            .any(|s| s.step_name == "teardown" && s.state == state::saga::StepState::Completed),
        "{replay_after:?}"
    );

    let after_audit: i64 = repo
        .store()
        .query_row("SELECT COUNT(*) FROM audit", [], |r| r.get(0))
        .unwrap();
    assert_eq!(
        after_audit,
        before_audit + 1,
        "only execution-lost is added to audit, never ordinary saga steps"
    );
}

#[test]
fn reconcile_recovers_orphaned_standalone_container_launch_saga() {
    let repo = Repo::new("standalone-orphan", 3600);
    let mut conn = repo.store();
    let tx = state::saga::begin(&mut conn).unwrap();
    let saga_id = "standalone:orphan-1";
    for (step_name, obj_kind, obj_name) in [
        ("create_network", "network", "harness-orphan-net"),
        ("start_sidecar", "container", "harness-orphan-proxy"),
        ("start_worker", "container", "harness-orphan"),
    ] {
        let key = format!("{saga_id}:{step_name}:{obj_name}");
        let step = match state::saga::begin_step(
            &tx,
            &state::saga::BeginStep {
                step_id: &key,
                saga_id,
                contour: state::saga::SagaContour::ContainerLaunch,
                step_name,
                idempotency_key: &key,
                payload: &json!({
                    "engine": "podman",
                    "object_kind": obj_kind,
                    "object_name": obj_name,
                }),
            },
            "2026-10-01T00:00:01+00:00",
        )
        .unwrap()
        {
            state::saga::BeginOutcome::Started(s) => s,
            other => panic!("{other:?}"),
        };
        if step_name == "create_network" {
            state::saga::complete_step(&tx, &step, &json!({}), "2026-10-01T00:00:02+00:00")
                .unwrap();
        }
    }
    tx.commit().unwrap();
    let before_audit: i64 = conn
        .query_row("SELECT COUNT(*) FROM audit", [], |r| r.get(0))
        .unwrap();

    repo.engine
        .answer(&["podman", "network", "rm"], Answer::success(""))
        .answer(&["podman", "rm"], Answer::success(""));

    let supervisor = repo.supervisor(Vec::new());
    supervisor.reconcile_all();

    let calls = repo.engine.calls();
    assert_eq!(
        calls,
        [
            vec!["podman", "rm", "--force", "harness-orphan"],
            vec!["podman", "rm", "--force", "harness-orphan-proxy"],
            vec!["podman", "network", "rm", "harness-orphan-net"],
        ]
    );
    let replay = state::saga::replay_saga(&conn, saga_id).unwrap();
    for step in &replay.steps {
        if step.step_name == "teardown" {
            assert_eq!(step.state, state::saga::StepState::Completed);
        } else {
            assert_eq!(step.state, state::saga::StepState::Compensated);
        }
    }
    let after_audit: i64 = conn
        .query_row("SELECT COUNT(*) FROM audit", [], |r| r.get(0))
        .unwrap();
    assert_eq!(
        after_audit, before_audit,
        "standalone teardown adds no audit rows"
    );
}

const FOREIGN_ID: &str = "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210";
const PROXY_ID: &str = "89abcdef0123456789abcdef0123456789abcdef0123456789abcdef01234567";

/// The engine lists a worker of this repository, a running sidecar of it and a worker of another
/// repository; its label filter narrows nothing.
fn two_repositories(repo: &Repo, worker_status: &str) {
    let labels = |repository: &Path| {
        json!({"harness.dispatch": DISPATCH, "harness.repository": repository,
               "harness.execution": "exec-old"})
    };
    let object = |id: &str, name: String, status: &str, repository: &Path| {
        json!({"Id": id, "Name": format!("/{name}"), "State": {"Status": status},
               "Config": {"Labels": labels(repository)}})
    };
    let elsewhere = Path::new("/elsewhere/.git");
    let listed = json!([
        object(
            WORKER_ID,
            format!("harness-{DISPATCH}"),
            worker_status,
            &repo.git_common
        ),
        object(
            PROXY_ID,
            format!("harness-{DISPATCH}-proxy"),
            "running",
            &repo.git_common
        ),
        object(
            FOREIGN_ID,
            format!("harness-{DISPATCH}"),
            "exited",
            elsewhere
        ),
    ]);
    repo.engine
        .answer(
            &["podman", "ps"],
            Answer::success(format!("{WORKER_ID}\n{PROXY_ID}\n{FOREIGN_ID}\n")),
        )
        .answer(&["podman", "network", "ls"], Answer::success(""))
        .answer(
            &["podman", "container", "inspect"],
            Answer::success(listed.to_string()),
        )
        .answer(
            &["podman", "inspect", "--format", "{{.Id}}", FOREIGN_ID],
            Answer::success(FOREIGN_ID),
        )
        .answer(
            &["podman", "inspect", "--format", "{{.Id}}"],
            Answer::failure("Error: no such object"),
        );
}

#[test]
fn container_objects_lists_only_this_repository_with_the_engines_asked_and_recorded() {
    let repo = Repo::new("objects", 3600);
    let supervisor = repo.supervisor(Vec::new());
    two_repositories(&repo, "exited");

    let listed = supervisor
        .container_objects(&repo.request(
            "container.objects",
            "objects-1".to_owned(),
            json!({"engines": ["podman"]}),
        ))
        .unwrap();

    let objects = listed["objects"].as_array().unwrap();
    let ids: Vec<&str> = objects.iter().map(|o| o["id"].as_str().unwrap()).collect();
    assert_eq!(ids, [WORKER_ID, PROXY_ID]);
    assert_eq!(objects[0]["engine"], "podman");
    assert_eq!(objects[0]["role"], "worker");
    assert_eq!(objects[0]["execution"], "exec-old");
    assert_eq!(objects[0]["execution_state"], Value::Null);
    repo.only_podman();
}

#[test]
fn container_remove_refuses_a_foreign_object_and_a_running_worker_and_never_a_volume() {
    let repo = Repo::new("remove", 3600);
    let supervisor = repo.supervisor(Vec::new());
    two_repositories(&repo, "running");
    let remove = |ids: &[&str]| {
        let objects: Vec<Value> = ids
            .iter()
            .map(|id| json!({"engine": "podman", "id": id}))
            .collect();
        supervisor
            .container_remove(&repo.request(
                "container.remove",
                format!("remove-{}", ids.len()),
                json!({"objects": objects}),
            ))
            .unwrap()
    };

    let refused = remove(&[FOREIGN_ID, WORKER_ID, PROXY_ID]);

    let failed: Vec<&str> = refused["failed"]
        .as_array()
        .unwrap()
        .iter()
        .map(|f| f["object"].as_str().unwrap())
        .collect();
    assert_eq!(failed.len(), 3, "{refused}");
    assert!(failed[0].contains(FOREIGN_ID), "{refused}");
    assert!(
        !repo.engine.calls().iter().any(|argv| argv[1] == "rm"),
        "nothing is removed"
    );

    repo.engine.clear();
    two_repositories(&repo, "exited");
    let missing = "0".repeat(64);
    let done = remove(&[PROXY_ID, WORKER_ID, &missing]);

    assert_eq!(
        done["removed"],
        json!([
            format!("container harness-{DISPATCH}"),
            format!("container harness-{DISPATCH}-proxy")
        ])
    );
    assert_eq!(done["missing"], json!([missing]));
    let removals: Vec<Vec<String>> = repo
        .engine
        .calls()
        .into_iter()
        .filter(|argv| argv[1] == "rm")
        .collect();
    assert_eq!(
        removals,
        [
            vec!["podman".to_owned(), "rm".to_owned(), WORKER_ID.to_owned()],
            vec![
                "podman".to_owned(),
                "rm".to_owned(),
                "--force".to_owned(),
                PROXY_ID.to_owned()
            ],
        ]
    );
    repo.only_podman();
}

#[test]
fn container_remove_refuses_an_object_of_a_live_execution() {
    let repo = Repo::new("live", 3600);
    let supervisor = repo.supervisor(Vec::new());
    repo.launch(&supervisor).unwrap();
    let id = repo.execution().unwrap().id;
    repo.engine
        .answer(&["podman", "ps"], Answer::success(WORKER_ID))
        .answer(&["podman", "network", "ls"], Answer::success(""))
        .answer(
            &["podman", "container", "inspect", WORKER_ID],
            Answer::success(
                json!([{"Id": WORKER_ID, "Name": format!("/harness-{DISPATCH}"), "State": {"Status": "exited"},
                        "Config": {"Labels": {"harness.dispatch": DISPATCH, "harness.repository": repo.git_common,
                                              "harness.execution": id}}}])
                .to_string(),
            ),
        );
    repo.engine.clear();

    let refused = supervisor
        .container_remove(&repo.request(
            "container.remove",
            "remove-live".to_owned(),
            json!({"objects": [{"engine": "podman", "id": WORKER_ID}]}),
        ))
        .unwrap();

    assert_eq!(refused["failed"].as_array().unwrap().len(), 1, "{refused}");
    assert!(!repo.engine.calls().iter().any(|argv| argv[1] == "rm"));
}

/// A runtime that dies at its first engine command `verb`.
struct DiesAt {
    scripted: Arc<Scripted>,
    verb: &'static str,
    armed: AtomicBool,
}

impl Engine for DiesAt {
    fn kind(&self) -> Kind {
        self.scripted.kind()
    }

    fn run(&self, argv: &[String], timeout: Duration) -> Answer {
        if argv.get(1).map(String::as_str) == Some(self.verb) {
            assert!(
                !self.armed.swap(false, Ordering::SeqCst),
                "the runtime dies at {}",
                self.verb
            );
        }
        self.scripted.run(argv, timeout)
    }
}

/// The value of a variable cargo sets for every test process.
fn cargo_variable(name: &str) -> String {
    std::env::var(name).unwrap_or_else(|_| panic!("cargo sets {name} for a test"))
}

#[test]
fn an_unfinished_launch_saves_the_logs_of_its_ended_worker_redacted_and_private() {
    let repo = Repo::new("unfinished-logs", 3600);
    // The shorter value lies inside the longer one and is listed first: replaced in list order,
    // the rest of the longer value would stay in the log.
    let names = ["CARGO_PKG_NAME", "CARGO_MANIFEST_DIR"];
    repo.rewrite_brief(|brief| {
        brief["runtime_access"]["environment"] = json!(names);
        common::bind_approval(brief);
    });
    let [short, long] = names.map(cargo_variable);
    assert!(long.contains(&short), "{long} holds {short}");
    let dying = Arc::new(DiesAt {
        scripted: Arc::clone(&repo.engine),
        verb: "start",
        armed: AtomicBool::new(true),
    });
    let crashing = repo.supervisor_on(Vec::new(), dying as Arc<dyn Engine>);
    let died = catch_unwind(AssertUnwindSafe(|| repo.launch(&crashing)));
    assert!(died.is_err(), "the runtime died before the receipt");
    let execution = repo.execution().unwrap();
    assert_eq!(execution.state, ExecutionState::Launching);
    assert_eq!(execution.container_id, None);
    repo.exited_worker(&execution.id);
    repo.engine.attach(
        &["podman", "logs"],
        Run::finish(format!("dir {long}/x name {short}\n"), "", 0),
    );

    let restarted = repo.supervisor(Vec::new());
    let lost = repo.wait_for(&restarted, ExecutionState::Lost);

    let logs = repo.state().join("executions").join(&lost.id);
    let stdout = fs::read_to_string(logs.join("stdout.log")).unwrap();
    assert_eq!(
        stdout,
        "dir [redacted:CARGO_MANIFEST_DIR]/x name [redacted:CARGO_PKG_NAME]\n"
    );
    for name in ["stdout.log", "stderr.log"] {
        let mode = fs::metadata(logs.join(name)).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600, "{name}");
    }
    let names: Vec<String> = fs::read_dir(&logs)
        .unwrap()
        .map(|entry| entry.unwrap().file_name().to_string_lossy().into_owned())
        .collect();
    assert!(
        !names
            .iter()
            .any(|name| name.ends_with(".partial") || name.ends_with(".streaming")),
        "{names:?}"
    );
}

#[test]
fn container_remove_refuses_an_id_that_looks_like_a_flag_without_asking_the_engine() {
    let repo = Repo::new("remove-flag", 3600);
    let supervisor = repo.supervisor(Vec::new());
    two_repositories(&repo, "exited");
    repo.engine.clear();

    let refused = supervisor
        .container_remove(&repo.request(
            "container.remove",
            "remove-flag".to_owned(),
            json!({"objects": [{"engine": "podman", "id": WORKER_ID},
                               {"engine": "podman", "id": "--help"}]}),
        ))
        .unwrap_err();

    assert_eq!(refused.code, ErrorCode::MalformedRequest, "{refused:?}");
    assert!(repo.engine.calls().is_empty(), "{:?}", repo.engine.calls());
}

/// The store refuses every `stopping` record for good.
fn refuse_stopping(repo: &Repo) {
    repo.store()
        .execute_batch(
            "CREATE TRIGGER refuse_stopping BEFORE UPDATE OF state ON executions
             WHEN NEW.state = 'stopping' BEGIN SELECT RAISE(ABORT, 'the stop is refused'); END;",
        )
        .unwrap();
}

/// Whether the engine got a `stop` or a `kill` within half a second.
fn stopped_or_killed(engine: &Scripted) -> bool {
    let until = Instant::now() + Duration::from_millis(500);
    loop {
        if engine
            .calls()
            .iter()
            .any(|argv| ["stop", "kill"].contains(&argv[1].as_str()))
        {
            return true;
        }
        if Instant::now() > until {
            return false;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
}

#[test]
fn a_worker_whose_stopping_record_is_refused_is_never_stopped_and_the_row_is_unknown() {
    let repo = Repo::new("stopping-refused", 3600);
    let supervisor = repo.supervisor(Vec::new());
    repo.launch(&supervisor).unwrap();
    let id = repo.execution().unwrap().id;
    repo.engine
        .answer(
            &["podman", "container", "inspect", "--format"],
            inspected("running", &id, &repo.git_common),
        )
        .answer(&["podman", "stop"], Answer::success(WORKER_ID))
        .answer(&["podman", "kill"], Answer::success(WORKER_ID));
    repo.store()
        .execute(
            "UPDATE executions SET execution_deadline = '2000-01-01T00:00:00+00:00' WHERE id = ?1",
            [&id],
        )
        .unwrap();
    refuse_stopping(&repo);
    repo.engine.clear();

    supervisor.reconcile_all();

    common::wait_until("the execution is unknown", Duration::from_secs(20), || {
        repo.execution().unwrap().state == ExecutionState::Unknown
    });
    let details: String = repo
        .store()
        .query_row(
            "SELECT details_json FROM audit WHERE action = 'execution-unknown'",
            [],
            |row| row.get(0),
        )
        .unwrap();
    let details: Value = serde_json::from_str(&details).unwrap();
    assert_eq!(details["facts"]["unrecorded"], "stopping");
    assert!(
        !stopped_or_killed(&repo.engine),
        "{:?}",
        repo.engine.calls()
    );
}

#[test]
fn a_missing_image_the_approval_pinned_none_of_is_refused_with_its_reason() {
    let repo = Repo::new("missing-image", 3600);
    repo.rewrite_brief(|brief| {
        brief["runtime_images"]["worker"] = Value::Null;
        common::bind_approval(brief);
    });
    repo.engine.answer(
        &[
            "podman", "image", "inspect", "--format", "{{.Id}}", WORKER_TAG,
        ],
        Answer::failure("Error: no such image"),
    );
    let supervisor = repo.supervisor(Vec::new());

    let refused = repo.launch(&supervisor).unwrap_err();

    assert_eq!(refused.code, ErrorCode::ApprovalMismatch, "{refused:?}");
    assert!(
        refused.message.contains(WORKER_TAG) && refused.message.contains("not present"),
        "{refused:?}"
    );
    assert!(repo.execution().is_none());
}
