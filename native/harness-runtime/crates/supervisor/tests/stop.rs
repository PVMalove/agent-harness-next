//! The deadline stop of an execution the supervisor launched from a cut-over store: SIGTERM to
//! the process group, SIGKILL after the grace when the group is still there, the row `stopping`
//! with the lease held meanwhile, and the exit evidence recorded with the lease release in one
//! transition; a group that outlives its leader holds the lease until the stop ends it (ADR 0022,
//! section 3).
#![cfg(target_os = "linux")]

mod common;

use std::fs;
use std::ops::Deref;
use std::sync::Arc;
use std::time::Duration;

use common::TestRepo;
use contracts::ExecutionState;
use nix::errno::Errno;
use nix::sys::signal::{Signal, killpg};
use nix::unistd::Pid;
use serde_json::{Value, json};
use state::executions::Execution;
use supervisor::Supervisor;

const DISPATCH: &str = "dispatch-11111111-0000-4000-8000-000000000001";

/// A repository cut over to the store, whose developer dispatch is dispatched with `script` as
/// its launch spec and `timeout` and `grace` as its pinned limits; the leftover process groups
/// are killed at the end.
struct Repo {
    repo: TestRepo,
    groups: Vec<i64>,
}

impl Deref for Repo {
    type Target = TestRepo;

    fn deref(&self) -> &TestRepo {
        &self.repo
    }
}

impl Repo {
    fn new(name: &str, script: &str, timeout: i64, grace: i64) -> Self {
        let repo = TestRepo::cut_over("hr-supervisor-stop", name);
        let (mut brief, mut status) = repo.records(DISPATCH);
        brief.insert("resolved_transport".to_owned(), json!("external"));
        brief.insert(
            "execution".to_owned(),
            json!({"supervisor": "harness-runtime", "timeout_seconds": timeout,
                   "stop_grace_seconds": grace, "poll_interval_seconds": 1}),
        );
        common::pin_hook_policy(&mut brief, &Value::Null);
        status.insert(
            "launch".to_owned(),
            json!({"argv": ["sh", "-c", script], "cwd": "/"}),
        );
        repo.write_records(DISPATCH, brief, status, "dispatched");
        Self {
            repo,
            groups: Vec::new(),
        }
    }

    fn execution(&self) -> Execution {
        self.repo.execution(DISPATCH).unwrap()
    }

    fn launch(&mut self, supervisor: &Arc<Supervisor>) -> Value {
        let request = common::request(
            "execution.launch",
            self.operation_id(DISPATCH, 1),
            json!({"dispatch_id": DISPATCH}),
        );
        let receipt = supervisor.launch(&request).unwrap();
        self.groups.push(receipt["pgid"].as_i64().unwrap());
        receipt
    }

    /// Wait until the execution is in `state`, and return it.
    fn wait_for(&self, state: ExecutionState, seconds: u64) -> Execution {
        let mut execution = self.execution();
        common::wait_until(
            &format!("the execution is {state:?}"),
            Duration::from_secs(seconds),
            || {
                execution = self.execution();
                execution.state == state
            },
        );
        execution
    }
}

impl Drop for Repo {
    fn drop(&mut self) {
        for group in &self.groups {
            let _ = killpg(group_of(*group), Signal::SIGKILL);
        }
    }
}

/// The process group `pgid`, signalled by the system call: a clean room may have no `kill`
/// program, only the builtin of a shell.
fn group_of(pgid: i64) -> Pid {
    Pid::from_raw(i32::try_from(pgid).unwrap())
}

fn group_alive(pgid: i64) -> bool {
    match killpg(group_of(pgid), None) {
        Ok(()) | Err(Errno::EPERM) => true,
        Err(Errno::ESRCH) => false,
        Err(err) => panic!("the process group {pgid} cannot be observed: {err}"),
    }
}

fn audit_actions(repo: &Repo) -> Vec<String> {
    let connection = repo.store();
    let mut statement = connection
        .prepare("SELECT action FROM audit WHERE action LIKE 'execution-%' ORDER BY seq")
        .unwrap();
    statement
        .query_map([], |row| row.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect()
}

#[test]
fn a_group_that_ignores_sigterm_is_killed_after_the_grace_and_the_lease_is_released_with_the_exit()
{
    let mut repo = Repo::new("ignores", "trap '' TERM; sleep 30 & wait", 1, 2);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let receipt = repo.launch(&supervisor);
    let pgid = receipt["pgid"].as_i64().unwrap();

    let stopping = repo.wait_for(ExecutionState::Stopping, 10);
    assert_eq!(stopping.lease_released_at, None);
    assert!(group_alive(pgid));
    let exited = repo.wait_for(ExecutionState::Exited, 20);
    let exit = exited.exit.unwrap();
    assert_eq!(exit["stopped_by"], "deadline");
    assert_eq!(exit["signal"], 9);
    assert_eq!(exit["source"], "wait-status");
    assert!(exit["term_sent_at"].is_string() && exit["kill_sent_at"].is_string());
    assert_eq!(exit["logs"].as_array().unwrap().len(), 2);
    assert!(exited.lease_released_at.is_some());
    assert!(!group_alive(pgid));
    assert_eq!(
        audit_actions(&repo),
        [
            "execution-launching",
            "execution-running",
            "execution-stopping",
            "execution-exited"
        ]
    );
}

#[test]
fn a_group_that_obeys_sigterm_ends_without_sigkill() {
    let mut repo = Repo::new("obeys", "sleep 30", 1, 10);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let receipt = repo.launch(&supervisor);

    let exited = repo.wait_for(ExecutionState::Exited, 10);
    let exit = exited.exit.unwrap();
    assert_eq!(exit["signal"], 15);
    assert_eq!(exit["kill_sent_at"], Value::Null);
    assert!(exited.lease_released_at.is_some());
    assert!(!group_alive(receipt["pgid"].as_i64().unwrap()));
}

#[test]
fn a_natural_exit_records_the_wait_status_and_releases_the_lease() {
    let mut repo = Repo::new("natural", "exit 3", 60, 1);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let receipt = repo.launch(&supervisor);
    // A repeat of the launch answers the stored receipt and starts nothing.
    let again = repo.launch(&supervisor);

    assert_eq!(again, receipt);
    let exited = repo.wait_for(ExecutionState::Exited, 10);
    assert_eq!(exited.exit.unwrap()["exit_code"], 3);
    assert!(exited.lease_released_at.is_some());
}

#[test]
fn an_exit_the_store_refuses_for_good_leaves_the_execution_unknown_with_the_lease_held() {
    let mut repo = Repo::new("refused", "sleep 1; exit 3", 60, 1);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    repo.launch(&supervisor);
    // The store refuses the exit for good: no retry of the watcher can record it.
    repo.store()
        .execute_batch(
            "CREATE TRIGGER refuse_exit BEFORE UPDATE OF state ON executions
             WHEN NEW.state = 'exited' BEGIN SELECT RAISE(ABORT, 'the exit is refused'); END;",
        )
        .unwrap();

    let unknown = repo.wait_for(ExecutionState::Unknown, 10);
    assert_eq!(unknown.lease_released_at, None);
    assert_eq!(unknown.exit, None);
    assert_eq!(
        audit_actions(&repo).last().map(String::as_str),
        Some("execution-unknown")
    );
}

/// Whether the process that started at `start_time` still holds `pid`, a zombie included.
fn holds(pid: i64, start_time: &str) -> bool {
    fs::read_to_string(format!("/proc/{pid}/stat"))
        .ok()
        .and_then(|line| supervisor::process::parse_stat(&line))
        .is_some_and(|(_, _, started)| started == start_time)
}

/// Whether `pid` is a process that runs: neither gone nor a zombie.
fn runs(pid: i64) -> bool {
    fs::read_to_string(format!("/proc/{pid}/stat"))
        .ok()
        .and_then(|line| {
            let (_, after) = line.rsplit_once(')')?;
            after.split_whitespace().next().map(|state| state != "Z")
        })
        .unwrap_or(false)
}

#[test]
fn a_stopping_record_refused_for_good_leaves_the_execution_unknown_and_reaps_the_child() {
    let mut repo = Repo::new("stopping-refused", "sleep 30", 1, 10);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let receipt = repo.launch(&supervisor);
    let pid = receipt["identity"]["pid"].as_i64().unwrap();
    let start_time = receipt["identity"]["start_time"]
        .as_str()
        .unwrap()
        .to_owned();
    // The store refuses the stop for good, after the SIGTERM went out.
    repo.store()
        .execute_batch(
            "CREATE TRIGGER refuse_stopping BEFORE UPDATE OF state ON executions
             WHEN NEW.state = 'stopping' BEGIN SELECT RAISE(ABORT, 'the stop is refused'); END;",
        )
        .unwrap();

    let unknown = repo.wait_for(ExecutionState::Unknown, 10);
    assert_eq!(unknown.lease_released_at, None);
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
    // The runtime reaps its own child: no zombie of the leader is left.
    common::wait_until(
        &format!("the leader {pid} is reaped"),
        Duration::from_secs(10),
        || !holds(pid, &start_time),
    );
    let mut lost = repo.execution();
    common::wait_until("the execution is lost", Duration::from_secs(20), || {
        supervisor.reconcile_all();
        lost = repo.execution();
        lost.state == ExecutionState::Lost
    });
    assert!(lost.lease_released_at.is_some());
    assert_eq!(
        audit_actions(&repo),
        [
            "execution-launching",
            "execution-running",
            "execution-unknown",
            "execution-lost"
        ]
    );
}

#[test]
fn a_group_that_outlives_its_leader_keeps_the_lease_until_the_deadline_stops_it() {
    let mut repo = Repo::new("outlived", "sleep 30 & exit 3", 2, 1);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));

    let receipt = repo.launch(&supervisor);
    let pgid = receipt["pgid"].as_i64().unwrap();

    // The leader exits at once: wait until it is reaped or a zombie, not for a fixed time.
    common::wait_until(
        &format!("the leader {pgid} ends"),
        Duration::from_secs(10),
        || !runs(pgid),
    );
    let running = repo.execution();
    assert_eq!(running.state, ExecutionState::Running);
    assert_eq!(running.lease_released_at, None);
    assert!(group_alive(pgid));
    let exited = repo.wait_for(ExecutionState::Exited, 20);
    let exit = exited.exit.unwrap();
    assert_eq!(exit["exit_code"], 3);
    assert_eq!(exit["stopped_by"], "deadline");
    assert!(exited.lease_released_at.is_some());
    assert!(!group_alive(pgid));
}

#[test]
fn the_longest_timeout_and_grace_neither_panic_nor_wrap_around() {
    // The longest timeout: the deadline never passes, and the natural exit is recorded.
    let mut repo = Repo::new("max-timeout", "exit 3", i64::MAX, i64::MAX);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));
    repo.launch(&supervisor);
    let exited = repo.wait_for(ExecutionState::Exited, 10);
    assert_eq!(exited.exit.unwrap()["exit_code"], 3);

    // The longest grace: SIGTERM ends the group, and no SIGKILL is ever due.
    let mut repo = Repo::new("max-grace", "sleep 30", 1, i64::MAX);
    let supervisor = Arc::new(Supervisor::new(Some(repo.state())));
    repo.launch(&supervisor);
    let exited = repo.wait_for(ExecutionState::Exited, 10);
    let exit = exited.exit.unwrap();
    assert_eq!(exit["signal"], 15);
    assert_eq!(exit["kill_sent_at"], Value::Null);
    assert!(exited.lease_released_at.is_some());
}
