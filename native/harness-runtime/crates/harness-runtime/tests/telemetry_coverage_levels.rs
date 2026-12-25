use std::fs;
use std::io::Write;
use std::path::PathBuf;
use std::process::Command;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

use contracts::{PROTOCOL_VERSION, Request, encode};
use ipc::{Lifetime, SecretToken, Session, Shared};
use rusqlite::Connection;
use serde_json::json;
use state::autopilot::{
    AutopilotLock, TrustedFixComment, guard_merge_target, verify_trusted_fix_source,
};
use state::orchestration_config::{LogLevel, LoggingConfig};
use supervisor::Supervisor;
use telemetry::{SharedWriter, TelemetryOptions, build_subscriber_with_options};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn temp_dir(label: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!(
        "hr-cov-levels-{label}-{}-{nanos}-{seq}",
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&path);
    fs::create_dir_all(&path).expect("create temp dir");
    path
}

struct SharedBuf(Arc<Mutex<Vec<u8>>>);
impl Write for SharedBuf {
    fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
        self.0.lock().expect("lock").write(buf)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        Ok(())
    }
}

type LogRow = (String, String, String, Option<String>, Option<String>);

fn read_rows(db_path: &std::path::Path) -> Vec<LogRow> {
    let conn = Connection::open(db_path).expect("open telemetry.sqlite3");
    conn.prepare(
        "SELECT level, source_context, message, dispatch_id, correlation_id \
         FROM telemetry_logs ORDER BY id ASC",
    )
    .expect("prepare")
    .query_map([], |row| {
        Ok((
            row.get(0)?,
            row.get(1)?,
            row.get(2)?,
            row.get(3)?,
            row.get(4)?,
        ))
    })
    .expect("query")
    .collect::<Result<_, _>>()
    .expect("collect")
}

fn make_request(op: &str, op_id: &str, payload: serde_json::Value) -> Vec<u8> {
    let req = Request {
        protocol_version: PROTOCOL_VERSION,
        operation: op.to_owned(),
        operation_id: op_id.to_owned(),
        request_deadline: u64::MAX / 2,
        batch_id: None,
        dispatch_id: None,
        candidate_sha: None,
        plan_digest: None,
        expected_revision: None,
        fencing_token: None,
        payload: Some(payload),
    };
    encode(&req).expect("encode request")
}

#[test]
fn ipc_supervisor_and_autopilot_denials_log_warn_without_leaking_secrets() {
    let base = temp_dir("coverage");
    let logs_dir = base.join("logs/runtime");
    let state_dir = base.join("state");
    fs::create_dir_all(&state_dir).expect("create state dir");

    let stderr_buf = Arc::new(Mutex::new(Vec::<u8>::new()));
    let stderr_writer: SharedWriter =
        Arc::new(Mutex::new(Box::new(SharedBuf(Arc::clone(&stderr_buf)))));

    let wrong_token = "wrong-ipc-secret-token-1597-ABCDEF";
    let real_token = "real-ipc-secret-token-1597-ZZZZZZ";

    let mut config = LoggingConfig::default();
    config.minimum_level.default = LogLevel::Information;
    config
        .minimum_level
        .overrides
        .insert("harness.runtime.ipc".to_owned(), LogLevel::Warning);
    config
        .minimum_level
        .overrides
        .insert("harness.runtime.poll".to_owned(), LogLevel::Warning);
    config.redirect_in_tui = false;
    config.redact_secrets = true;

    let (subscriber, _handle, _stats) = build_subscriber_with_options(
        &logs_dir,
        config,
        TelemetryOptions {
            clock: Arc::new(|| 1_792_653_019_972_174),
            extra_secrets: vec![wrong_token.to_owned(), real_token.to_owned()],
            stderr_writer: Some(stderr_writer),
            include_env_secrets: false,
        },
    );

    let shared = Shared {
        token: SecretToken::new(real_token.to_owned()),
        repo_id: "0123456789abcdef".to_owned(),
        server_version: "test".to_owned(),
        state_dir: Some(state_dir.clone()),
        snapshots: Default::default(),
        supervisor: Arc::new(Supervisor::new(Some(state_dir.clone()))),
        lifetime: Arc::new(Lifetime::manual()),
        autopilot: Default::default(),
    };

    tracing::subscriber::with_default(subscriber, || {
        let mut session = Session::for_peer(Some(1234));
        // Wrong token must log Warning without leaking token.
        let bad_hello = make_request(
            "hello",
            "op-hello-bad",
            json!({
                "protocol": {
                    "min": PROTOCOL_VERSION,
                    "max": PROTOCOL_VERSION,
                },
                "client_version": "test",
                "token": wrong_token,
                "repo_root": base.to_string_lossy(),
            }),
        );
        let reply = session.handle(&shared, &bad_hello, 100);
        assert!(reply.close);

        // Request before hello -> Warning.
        let pre_hello = make_request("status", "op-pre-hello", json!({}));
        let reply = session.handle(&shared, &pre_hello, 100);
        assert!(reply.close);

        // Supervisor denials (no store records -> denied/malformed).
        let sup = Supervisor::new(Some(state_dir.clone()));
        let sup = Arc::new(sup);
        let launch_req = Request {
            protocol_version: PROTOCOL_VERSION,
            operation: "execution.launch".to_owned(),
            operation_id: "op-launch-1".to_owned(),
            request_deadline: u64::MAX / 2,
            batch_id: Some("batch-1597".to_owned()),
            dispatch_id: Some("dispatch-missing".to_owned()),
            candidate_sha: None,
            plan_digest: None,
            expected_revision: None,
            fencing_token: None,
            payload: Some(json!({"dispatch_id": "dispatch-missing"})),
        };
        let _ = sup.launch(&launch_req);
        let cont_req = Request {
            protocol_version: PROTOCOL_VERSION,
            operation: "container.observe".to_owned(),
            operation_id: "op-cont-1".to_owned(),
            request_deadline: u64::MAX / 2,
            batch_id: None,
            dispatch_id: None,
            candidate_sha: None,
            plan_digest: None,
            expected_revision: None,
            fencing_token: None,
            payload: Some(json!({"plan": {
                "plan_digest": "0123456789abcdef",
                "container": {
                    "engine": "podman",
                    "worker_image": "localhost/test:1",
                },
                "network": {"hosts": []},
                "environment": [],
                "requirements": [{
                    "resource": "git_common",
                    "path": "/nonexistent/repo/.git",
                    "access": "read",
                }],
            }})),
        };
        let _ = sup.container_observe(&cont_req);

        // Autopilot denials.
        assert!(guard_merge_target("master", "master").is_err());
        assert!(!verify_trusted_fix_source(
            &TrustedFixComment {
                author: "evil".to_owned(),
                author_association: "NONE".to_owned(),
                body: "fix".to_owned(),
            },
            &["trusted-user"],
        ));
        let lock1 = AutopilotLock::acquire(&state_dir).expect("first lock");
        assert!(AutopilotLock::acquire(&state_dir).is_err());
        drop(lock1);
    });

    let rows = read_rows(&logs_dir.join("telemetry.sqlite3"));
    assert!(
        rows.iter().any(|(lvl, ctx, _, _, corr)| lvl == "Warning"
            && ctx == "harness.runtime.ipc.session"
            && corr.as_deref() == Some("op-hello-bad")),
        "expected IPC Warning with correlation_id: {rows:?}"
    );
    assert!(
        rows.iter()
            .any(|(lvl, ctx, _, _, _)| lvl == "Warning" && ctx == "harness.runtime.autopilot"),
        "expected Autopilot Warning: {rows:?}"
    );
    assert!(
        rows.iter()
            .any(|(lvl, ctx, _, _, _)| lvl == "Warning"
                && ctx == "harness.runtime.supervisor.container"),
        "expected supervisor container Warning: {rows:?}"
    );
    for (_, _, msg, _, _) in &rows {
        assert!(
            !msg.contains(wrong_token),
            "wrong token leaked to SQLite: {msg}"
        );
        assert!(
            !msg.contains(real_token),
            "real token leaked to SQLite: {msg}"
        );
    }
    let stderr_text = String::from_utf8(stderr_buf.lock().expect("lock").clone()).expect("utf8");
    assert!(
        !stderr_text.contains(wrong_token),
        "wrong token leaked to stderr"
    );
    assert!(
        !stderr_text.contains(real_token),
        "real token leaked to stderr"
    );

    let clef_files: Vec<_> = fs::read_dir(&logs_dir)
        .expect("read logs dir")
        .filter_map(Result::ok)
        .filter(|e| e.file_name().to_string_lossy().ends_with(".clef.jsonl"))
        .collect();
    assert!(!clef_files.is_empty());
    for entry in clef_files {
        let text = fs::read_to_string(entry.path()).expect("read clef");
        assert!(!text.contains(wrong_token), "wrong token leaked to CLEF");
        assert!(!text.contains(real_token), "real token leaked to CLEF");
    }

    let _ = fs::remove_dir_all(&base);
}

#[test]
fn cli_refusal_keeps_clean_error_and_remedy_output() {
    let bin = env!("CARGO_BIN_EXE_harness-runtime");
    let output = Command::new(bin)
        .args(["migrate", "--repo", "/nonexistent-harness-repo-1597"])
        .output()
        .expect("run harness-runtime");
    assert_eq!(output.status.code(), Some(2));
    assert!(output.stdout.is_empty(), "refusal must not pollute stdout");
    let stderr = String::from_utf8_lossy(&output.stderr);
    assert!(stderr.contains("ERROR:"), "missing ERROR line: {stderr}");
    assert!(stderr.contains("REMEDY:"), "missing REMEDY line: {stderr}");
}
