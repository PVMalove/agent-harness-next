//! Integration tests for the singleton `auto_pilot` daemon inside `harness-runtime serve`.
#![cfg(target_os = "linux")]

use std::fs;
use std::io::{BufRead, BufReader};
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::atomic::{AtomicUsize, Ordering};

use contracts::ErrorCode;
use ipc::MAX_SOCKET_PATH_BYTES;
use serde_json::json;
use state::autopilot::{AUTOPILOT_LOCK_FILE, AutopilotLock};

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
            "hr-autopilot-daemon-{name}-{}-{n}",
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

fn setup_repo(name: &str, approval_policy: &str) -> Scratch {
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

    let config = json!({
        "approval_policy": approval_policy,
        "human_approval_gate": "trusted",
        "worker_attestation_required": true,
        "autopilot_policy": {
            "profile": "prod",
            "on_ticket_failure": "stop",
            "final_pr_mode": "draft"
        }
    });
    fs::write(
        repo.0.join(".harness/orchestration.json"),
        serde_json::to_string_pretty(&config).unwrap(),
    )
    .unwrap();

    let runtime_dir = RuntimeDir::new("autopilot-migrate-xdg");
    let out = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args([
            "migrate",
            "--repo",
            repo.0.to_str().unwrap(),
            "--approved-by",
            "human:operator",
            "--approved-at",
            "2026-12-01T09:00:00+00:00",
            "--reason",
            "autopilot daemon test",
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

#[test]
fn serve_with_auto_pilot_holds_singleton_lock_and_refuses_second_instance() {
    let repo = setup_repo("singleton", "auto_pilot");
    let runtime_dir = RuntimeDir::new("autopilot-serve-xdg");

    let mut child = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args(["serve", "--repo", repo.0.to_str().unwrap()])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();

    let mut ready_line = String::new();
    BufReader::new(child.stdout.take().unwrap())
        .read_line(&mut ready_line)
        .unwrap();
    assert!(
        ready_line.contains("\"ready\""),
        "serve did not become ready: {ready_line:?}"
    );

    // Second lock acquisition fails with LeaseHeld while serve is alive.
    let err = AutopilotLock::acquire(&repo.state()).unwrap_err();
    assert_eq!(err.code, ErrorCode::LeaseHeld);

    // Stop cleanly and verify the singleton lock is released.
    let stop_out = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args(["stop", "--repo", repo.0.to_str().unwrap()])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .output()
        .unwrap();
    assert!(stop_out.status.success());
    let _ = child.wait();

    // Holding autopilot.lock before starting serve causes exit code 2 (refused).
    let held = AutopilotLock::acquire(&repo.state()).unwrap();
    let refused = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args(["serve", "--repo", repo.0.to_str().unwrap()])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .output()
        .unwrap();
    assert_eq!(refused.status.code(), Some(2));
    let stderr = String::from_utf8_lossy(&refused.stderr);
    assert!(
        stderr.contains("lease_held") && stderr.contains("autopilot"),
        "unexpected stderr: {stderr}"
    );
    drop(held);
}

#[test]
fn serve_with_manual_all_does_not_activate_autopilot_daemon() {
    let repo = setup_repo("manual", "manual_all");
    let runtime_dir = RuntimeDir::new("autopilot-manual-xdg");

    let mut child = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args(["serve", "--repo", repo.0.to_str().unwrap()])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();

    let mut ready_line = String::new();
    BufReader::new(child.stdout.take().unwrap())
        .read_line(&mut ready_line)
        .unwrap();
    assert!(ready_line.contains("\"ready\""), "{ready_line:?}");
    assert!(
        !repo.state().join(AUTOPILOT_LOCK_FILE).exists(),
        "manual_all must not start autopilot daemon or create autopilot.lock"
    );

    let stop_out = Command::new(env!("CARGO_BIN_EXE_harness-runtime"))
        .args(["stop", "--repo", repo.0.to_str().unwrap()])
        .env("XDG_RUNTIME_DIR", runtime_dir.path())
        .output()
        .unwrap();
    assert!(stop_out.status.success());
    let _ = child.wait();
}
