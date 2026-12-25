//! End-to-end `harness-runtime serve` crash-recovery test (with a fake `podman` CLI on `PATH`)
//! and proof that `telemetry_logs` (`telemetry.sqlite3`) and ordinary `saga_steps` never write
//! into `runtime.db::audit` (ADR 0054).
#![cfg(target_os = "linux")]

use std::fs;
use std::io::{BufRead, BufReader};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};

use rusqlite::Connection;
use serde_json::json;
use state::orchestration_config::{LogLevel, SqliteSinkConfig};
use state::saga::{self, BeginOutcome, BeginStep, SagaContour, StepState};
use telemetry::{RUNTIME_LOGS_REL, SqliteTelemetrySink, TelemetryEvent};

use ipc::MAX_SOCKET_PATH_BYTES;

#[path = "../../ipc/tests/support/runtime_dir.rs"]
mod runtime_dir;
use runtime_dir::RuntimeDir;

const FIXTURE: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/../state/tests/fixtures/legacy_v3"
);

struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Self {
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        let n = NEXT.fetch_add(1, Ordering::Relaxed);
        let root = std::env::temp_dir().join(format!(
            "hr-saga-recovery-{name}-{}-{n}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&root);
        fs::create_dir_all(&root).unwrap();
        fs::set_permissions(&root, fs::Permissions::from_mode(0o700)).unwrap();
        Self(root)
    }

    fn state(&self) -> PathBuf {
        self.0.join(".harness/orchestration/state")
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

fn copy_tree(from: &Path, to: &Path) {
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

fn setup_cut_over_repo(name: &str) -> Scratch {
    let repo = Scratch::new(name);
    fs::create_dir(repo.0.join(".git")).unwrap();
    copy_tree(Path::new(FIXTURE), &repo.state());
    let pointer: serde_json::Value =
        serde_json::from_slice(&fs::read(repo.state().join("ledger.json")).unwrap()).unwrap();
    let gen_dir = repo
        .state()
        .join("generations")
        .join(pointer["generation"].as_str().unwrap());
    let _ = fs::remove_file(gen_dir.join("qa-lane/lease.json"));
    let _ = fs::remove_file(gen_dir.join("qa-lane/queue/00000000000000000001-dispatch.json"));

    let runtime_dir = RuntimeDir::new("migrate-xdg");
    let out = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args([
            "migrate",
            "--repo",
            repo.0.to_str().unwrap(),
            "--approved-by",
            "human:operator",
            "--approved-at",
            "2026-10-27T09:00:00+00:00",
            "--reason",
            "saga recovery integration test",
        ])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .output()
        .unwrap();
    assert!(
        out.status.success(),
        "migrate failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    repo
}

fn install_fake_podman(dir: &Path, log_file: &Path) -> PathBuf {
    let bin = dir.join("fake-bin");
    fs::create_dir_all(&bin).unwrap();
    let script = bin.join("podman");
    let body = format!(
        "#!/bin/sh\nprintf '%s\\n' \"$*\" >> '{}'\nexit 0\n",
        log_file.display()
    );
    fs::write(&script, body).unwrap();
    fs::set_permissions(&script, fs::Permissions::from_mode(0o755)).unwrap();
    bin
}

#[test]
fn serve_restart_recovers_incomplete_container_saga_and_isolates_telemetry_from_audit() {
    let repo = setup_cut_over_repo("serve-recovery");
    let store_path = repo.state().join("runtime.db");
    let mut conn = Connection::open(&store_path).unwrap();

    // Seed an incomplete standalone container_launch saga simulating a mid-launch crash.
    let tx = saga::begin(&mut conn).unwrap();
    let saga_id = "standalone:serve-crash-1";
    for (step_name, obj_kind, obj_name, complete) in [
        ("create_network", "network", "harness-serve-net", true),
        ("start_sidecar", "container", "harness-serve-proxy", true),
        ("start_worker", "container", "harness-serve-worker", false),
    ] {
        let key = format!("{saga_id}:{step_name}:{obj_name}");
        let step = match saga::begin_step(
            &tx,
            &BeginStep {
                step_id: &key,
                saga_id,
                contour: SagaContour::ContainerLaunch,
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
            BeginOutcome::Started(s) => s,
            other => panic!("{other:?}"),
        };
        if complete {
            saga::complete_step(&tx, &step, &json!({}), "2026-10-01T00:00:02+00:00").unwrap();
        }
    }
    tx.commit().unwrap();

    // Write structured telemetry rows into telemetry.sqlite3 in parallel.
    let sink = SqliteTelemetrySink::new(repo.0.join(RUNTIME_LOGS_REL), SqliteSinkConfig::default());
    sink.write(&TelemetryEvent {
        timestamp: "2026-10-01T00:00:03.000000Z".to_owned(),
        level: LogLevel::Information,
        source_context: "harness.runtime.saga".to_owned(),
        message: "step started".to_owned(),
        message_template: None,
        source: "runtime",
        correlation_id: Some("corr-1".to_owned()),
        saga_id: Some(saga_id.to_owned()),
        step_id: Some("step-1".to_owned()),
        epic_id: None,
        batch_id: None,
        dispatch_id: None,
        ticket: None,
        properties: Default::default(),
    })
    .unwrap();

    let audit_before: i64 = conn
        .query_row("SELECT COUNT(*) FROM audit", [], |r| r.get(0))
        .unwrap();
    drop(conn);

    // Spawn `harness-runtime serve` with fake `podman` on PATH.
    let podman_log = repo.0.join("podman.calls");
    let fake_bin = install_fake_podman(&repo.0, &podman_log);
    let path_env = format!(
        "{}:{}",
        fake_bin.display(),
        std::env::var("PATH").unwrap_or_default()
    );
    let runtime_dir = RuntimeDir::new("serve-recovery-xdg");
    let mut child = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args(["serve", "--repo", repo.0.to_str().unwrap()])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .env("PATH", &path_env)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();

    let mut ready_line = String::new();
    BufReader::new(child.stdout.take().unwrap())
        .read_line(&mut ready_line)
        .unwrap();
    let _ = child.kill();
    let _ = child.wait();
    assert!(
        ready_line.contains("\"ready\""),
        "serve did not become ready: {ready_line:?}"
    );

    // Verify fake `podman` tore down worker -> sidecar -> network before `ready`.
    let calls: Vec<String> = fs::read_to_string(&podman_log)
        .unwrap()
        .lines()
        .map(str::to_owned)
        .collect();
    assert_eq!(
        calls,
        [
            "rm --force harness-serve-worker",
            "rm --force harness-serve-proxy",
            "network rm harness-serve-net",
        ]
    );

    let conn = Connection::open(&store_path).unwrap();
    let replay = saga::replay_saga(&conn, saga_id).unwrap();
    for step in &replay.steps {
        if step.step_name == "teardown" {
            assert_eq!(step.state, StepState::Completed, "{step:?}");
        } else {
            assert_eq!(step.state, StepState::Compensated, "{step:?}");
        }
    }

    // Verify neither ordinary saga_steps nor telemetry_logs wrote into `audit`.
    let audit_after: i64 = conn
        .query_row("SELECT COUNT(*) FROM audit", [], |r| r.get(0))
        .unwrap();
    assert_eq!(audit_after, audit_before);

    // Verify telemetry.sqlite3 stored the manual event and startup reconciliation log separately.
    let tele_conn = Connection::open(sink.db_path()).unwrap();
    let tele_messages: Vec<String> = tele_conn
        .prepare("SELECT message FROM telemetry_logs ORDER BY id")
        .unwrap()
        .query_map([], |r| r.get(0))
        .unwrap()
        .map(Result::unwrap)
        .collect();
    assert!(
        tele_messages.iter().any(|m| m == "step started"),
        "{tele_messages:?}"
    );
    assert!(
        tele_messages
            .iter()
            .any(|m| m.contains("startup reconciliation of executions and saga_steps completed")),
        "{tele_messages:?}"
    );

    // Full store validation succeeds.
    assert_eq!(
        state::validate::validate(&repo.state(), true).unwrap()["valid"],
        true
    );
}
