//! The Windows launch of the supervisor from a cut-over store: the leader runs with the labels in
//! the job object derived from its operation id, the receipt records its pid, creation time and
//! job, its exit is recorded with the exit code of the held handle, a launch the OS refuses
//! leaves no process and no job, a job name that exists is never taken over, and a container
//! brief is refused before the intent (ADR 0022, sections 2 and 3). The job of a launch holds the
//! leader and the console host of its hidden console; the test prints them as `JOB-MEMBERS`. The
//! executions are Python scripts of the `python` on PATH. Runs in the Windows CI job only.
#![cfg(windows)]

mod common;
mod windows_job;

use std::fs;
use std::ops::Deref;
use std::sync::Arc;
use std::time::{Duration, Instant};

use common::TestRepo;
use contracts::{ErrorBody, ErrorCode, ExecutionState};
use platform_ffi::{Job, JobAccess, Process, current_user_sid};
use serde_json::{Value, json};
use state::executions::Execution;
use supervisor::{Supervisor, job};
use windows_job::Expected;

const DISPATCH: &str = "dispatch-11111111-0000-4000-8000-000000000001";
const SLEEPER: &str = "import os, time\nprint(os.environ['HARNESS_OPERATION_ID'], flush=True)\nwhile True: time.sleep(0.1)";

/// A repository cut over to the store, whose developer dispatch is dispatched with `argv` as its
/// launch spec; the job of the execution is terminated at the end.
struct Repo {
    repo: TestRepo,
}

impl Deref for Repo {
    type Target = TestRepo;

    fn deref(&self) -> &TestRepo {
        &self.repo
    }
}

impl Repo {
    fn new(name: &str, argv: &[&str], docker: bool) -> Self {
        let repo = TestRepo::cut_over("hr-supervisor-win", name);
        let (mut brief, mut status) = repo.records(DISPATCH);
        brief.insert("resolved_transport".to_owned(), json!("external"));
        // The tests run in parallel: each brief, so each operation id and job name, is its own.
        brief.insert("test_case".to_owned(), json!(name));
        brief.insert(
            "execution".to_owned(),
            json!({"supervisor": "harness-runtime", "timeout_seconds": 300,
                   "stop_grace_seconds": 5, "poll_interval_seconds": 1}),
        );
        if docker {
            brief.insert(
                "runtime_access".to_owned(),
                json!({"runtime_extension": "docker"}),
            );
        }
        common::pin_hook_policy(&mut brief, &Value::Null);
        status.insert(
            "launch".to_owned(),
            json!({"argv": argv, "cwd": std::env::temp_dir()}),
        );
        repo.write_records(DISPATCH, brief, status, "dispatched");
        Self { repo }
    }

    fn execution(&self) -> Option<Execution> {
        self.repo.execution(DISPATCH)
    }

    fn operation_id(&self) -> String {
        self.repo.operation_id(DISPATCH, 1)
    }

    fn launch(&self, supervisor: &Arc<Supervisor>) -> Result<Value, ErrorBody> {
        supervisor.launch(&common::request(
            "execution.launch",
            self.operation_id(),
            json!({"dispatch_id": DISPATCH}),
        ))
    }

    /// Wait up to `seconds` until the execution is in `state`, and return it.
    fn wait_for(&self, state: ExecutionState, seconds: u64) -> Execution {
        let until = Instant::now() + Duration::from_secs(seconds);
        loop {
            let execution = self.execution().unwrap();
            if execution.state == state {
                return execution;
            }
            assert!(
                Instant::now() <= until,
                "the execution is not {state:?} within {seconds} s; execution: {execution:?}; job members: {}; leader stdout: {:?}",
                self.members(),
                self.stdout(&execution.id)
            );
            std::thread::sleep(Duration::from_millis(50));
        }
    }

    /// The pids of the members of the job of the execution, for the message of a wait in vain.
    fn members(&self) -> String {
        match Job::open(&job::name(&self.operation_id()), JobAccess::Query) {
            Ok(Some(job)) => format!("{:?}", job.processes()),
            Ok(None) => "no job object".to_owned(),
            Err(err) => format!("the job object cannot be opened: {err}"),
        }
    }

    fn stdout(&self, operation_id: &str) -> String {
        fs::read_to_string(
            self.state()
                .join("executions")
                .join(operation_id)
                .join("stdout.log"),
        )
        .unwrap_or_default()
    }
}

impl Drop for Repo {
    fn drop(&mut self) {
        if let Ok(Some(job)) = Job::open(&job::name(&self.operation_id()), JobAccess::Control) {
            let _ = job.terminate(1);
        }
        // The terminated processes release their files soon after: repeat the removal until then.
        let until = std::time::Instant::now() + Duration::from_secs(30);
        while fs::remove_dir_all(&self.root).is_err()
            && self.root.exists()
            && std::time::Instant::now() < until
        {
            std::thread::sleep(Duration::from_millis(20));
        }
    }
}

#[test]
fn a_launch_runs_the_leader_with_its_labels_in_the_job_of_its_operation_id() {
    let repo = Repo::new("launch", &["python", "-c", SLEEPER], false);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));
    let operation_id = repo.operation_id();

    let receipt = repo.launch(&supervisor).unwrap();

    let name = job::name(&operation_id);
    assert_eq!(receipt["accounting"], "job-object");
    assert_eq!(receipt["job"], name.as_str());
    assert_eq!(receipt["state"], "running");
    let pid = receipt["identity"]["pid"].as_i64().unwrap();
    assert_eq!(receipt["pgid"].as_i64(), Some(pid));
    let leader = Process::open(u32::try_from(pid).unwrap()).unwrap().unwrap();
    assert_eq!(
        receipt["identity"]["start_time"],
        leader.creation_time().unwrap().to_string()
    );
    let job = Job::open(&name, JobAccess::Query).unwrap().unwrap();
    assert!(job.contains(&leader).unwrap());
    assert_eq!(job.limit_flags().unwrap(), 0);
    let execution = repo.execution().unwrap();
    assert_eq!(execution.launch["job"], name.as_str());
    assert_eq!(execution.state, ExecutionState::Running);
    // The leader resumed and carries its label.
    let until = Instant::now() + Duration::from_secs(20);
    while !repo.stdout(&operation_id).contains(&operation_id) && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(50));
    }
    assert!(
        repo.stdout(&operation_id).contains(&operation_id),
        "the leader printed no label within 20 s; stdout: {:?}; job members: {}; execution: {:?}",
        repo.stdout(&operation_id),
        repo.members(),
        repo.execution()
    );
    // The job holds the leader and the console host of its hidden console, and nothing else.
    let leader_pid = leader.pid();
    let before = windows_job::wait_for(
        &job,
        "launch",
        &[
            Expected::python("leader", leader_pid),
            Expected::console_host_of(leader_pid),
        ],
        20,
    );
    // A repeat answers the stored receipt and starts nothing.
    assert_eq!(repo.launch(&supervisor).unwrap(), receipt);
    let after = windows_job::members(&job);
    windows_job::print("launch repeated", &after);
    assert_eq!(
        windows_job::pids(&after),
        windows_job::pids(&before),
        "{}",
        windows_job::text(&after)
    );
    assert_eq!(
        usize::try_from(job.active_processes().unwrap()).unwrap(),
        after.len(),
        "{}",
        windows_job::text(&after)
    );
}

#[test]
fn a_natural_exit_is_recorded_with_its_exit_code_and_releases_the_lease() {
    let repo = Repo::new(
        "natural",
        &[
            "python",
            "-c",
            "import sys, time\ntime.sleep(1)\nsys.exit(259)",
        ],
        false,
    );
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    repo.launch(&supervisor).unwrap();

    let exited = repo.wait_for(ExecutionState::Exited, 30);
    let exit = exited.exit.unwrap();
    assert_eq!(exit["exit_code"], 259);
    assert_eq!(exit["signal"], Value::Null);
    assert_eq!(exit["source"], "wait-status");
    assert_eq!(exit["logs"].as_array().unwrap().len(), 2);
    assert!(exited.lease_released_at.is_some());
}

#[test]
fn a_launch_the_os_refuses_leaves_no_process_and_no_job() {
    let repo = Repo::new("refused", &["harness-no-such-program-806"], false);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let err = repo.launch(&supervisor).unwrap_err();

    assert_eq!(err.code, ErrorCode::EngineUnavailable, "{err:?}");
    let execution = repo.execution().unwrap();
    assert_eq!(execution.state, ExecutionState::Lost);
    assert!(
        Job::open(&job::name(&repo.operation_id()), JobAccess::Query)
            .unwrap()
            .is_none()
    );
    // A repeat answers the stored failure and launches nothing.
    assert_eq!(
        repo.launch(&supervisor).unwrap_err().code,
        ErrorCode::EngineUnavailable
    );
}

#[test]
fn a_job_name_that_exists_is_never_taken_over_by_a_launch() {
    let repo = Repo::new("taken", &["python", "-c", SLEEPER], false);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));
    let name = job::name(&repo.operation_id());
    let foreign = Job::create(&name, &current_user_sid().unwrap()).unwrap();

    let err = repo.launch(&supervisor).unwrap_err();

    assert_eq!(err.code, ErrorCode::EngineUnavailable, "{err:?}");
    assert_eq!(repo.execution().unwrap().state, ExecutionState::Lost);
    assert_eq!(foreign.active_processes().unwrap(), 0);
}

#[test]
fn a_container_brief_is_refused_before_the_intent() {
    let repo = Repo::new("container", &["python", "-c", SLEEPER], true);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let err = repo.launch(&supervisor).unwrap_err();

    assert_eq!(err.code, ErrorCode::PolicyDenied, "{err:?}");
    assert_eq!(repo.execution(), None);
}
