use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::{SystemTime, UNIX_EPOCH};

use rusqlite::Connection;
use serde_json::json;
use state::orchestration_config::{LogLevel, LoggingConfig};
use telemetry::{TelemetryOptions, build_subscriber_with_options};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn temp_dir(label: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!(
        "hr-telemetry-levels-{label}-{}-{nanos}-{seq}",
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&path);
    fs::create_dir_all(&path).expect("create temp dir");
    path
}

fn default_test_config() -> LoggingConfig {
    let mut config = LoggingConfig::default();
    config.minimum_level.overrides.clear();
    config.minimum_level.default = LogLevel::Information;
    config.redirect_in_tui = true;
    config
}

fn read_rows(db_path: &std::path::Path) -> Vec<(String, String, Option<String>)> {
    let conn = Connection::open(db_path).expect("open telemetry.sqlite3");
    conn.prepare("SELECT level, source_context, correlation_id FROM telemetry_logs ORDER BY id ASC")
        .expect("prepare query")
        .query_map([], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))
        .expect("run query")
        .collect::<Result<_, _>>()
        .expect("collect rows")
}

#[test]
fn state_policy_denial_logs_warning_or_error_without_touching_audit() {
    let base = temp_dir("state-policy");
    let state_dir = base.join("state");
    let logs_dir = base.join("logs/runtime");
    fs::create_dir_all(&state_dir).expect("create state dir");

    let runtime_db = state_dir.join("runtime.db");
    state::schema::create(&runtime_db).expect("create runtime.db");
    let runtime_conn = Connection::open(&runtime_db).expect("open runtime.db");
    let initial_audit: i64 = runtime_conn
        .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
        .expect("count audit before");
    assert_eq!(initial_audit, 0);

    let (subscriber, _handle, _stats) = build_subscriber_with_options(
        &logs_dir,
        default_test_config(),
        TelemetryOptions {
            clock: Arc::new(|| 1_792_653_019_972_174),
            extra_secrets: Vec::new(),
            stderr_writer: None,
            include_env_secrets: false,
        },
    );

    let bad_batch = json!({
        "batch_id": "batch-invalid-id",
        "scope_extensions": [{"bad": true}]
    })
    .as_object()
    .cloned()
    .expect("batch object");

    let mut records: state::policy::Records<'_> = BTreeMap::new();
    records.insert("batches/batch-invalid-id.json", bad_batch.clone());

    tracing::subscriber::with_default(subscriber, || {
        let span = tracing::info_span!("state_policy_check", correlation_id = "corr-state-1");
        let _entered = span.enter();
        assert!(state::policy::validate_batches(&records).is_err());
        drop(_entered);

        // Also trigger a denial outside any span to prove fallback correlation_id generation.
        assert!(state::policy::scope_extensions(&bad_batch).is_err());
    });

    let rows = read_rows(&logs_dir.join("telemetry.sqlite3"));
    assert!(
        rows.len() >= 2,
        "expected at least 2 policy denial events, got {rows:?}"
    );
    for (level, source_context, corr) in &rows {
        assert_eq!(source_context, "harness.runtime.state.policy");
        assert!(
            matches!(level.as_str(), "Warning" | "Error"),
            "unexpected level {level}"
        );
        assert!(
            corr.as_deref().is_some_and(|c| !c.is_empty()),
            "missing correlation_id in {rows:?}"
        );
    }
    assert!(
        rows.iter()
            .any(|(_, _, corr)| corr.as_deref() == Some("corr-state-1")),
        "expected span correlation_id to propagate: {rows:?}"
    );
    assert!(
        rows.iter().any(|(level, _, corr)| level == "Warning"
            && corr.as_deref().is_some_and(|c| c.starts_with("rt-"))),
        "expected fallback correlation_id for unspanned warning: {rows:?}"
    );

    let final_audit: i64 = runtime_conn
        .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
        .expect("count audit after");
    assert_eq!(final_audit, 0, "policy telemetry must never write to audit");

    let _ = fs::remove_dir_all(&base);
}

#[test]
fn engine_policy_denial_logs_warning_or_error_with_source_context_and_correlation_id() {
    let base = temp_dir("engine-policy");
    let logs_dir = base.join("logs/runtime");

    let (subscriber, _handle, _stats) = build_subscriber_with_options(
        &logs_dir,
        default_test_config(),
        TelemetryOptions {
            clock: Arc::new(|| 1_792_653_019_972_174),
            extra_secrets: Vec::new(),
            stderr_writer: None,
            include_env_secrets: false,
        },
    );

    let root = base.to_string_lossy().into_owned();
    let protected_abs = vec![base.clone()];
    let protected_rel = vec![PathBuf::from("relative/protected.sock")];

    tracing::subscriber::with_default(subscriber, || {
        let span = tracing::info_span!("engine_policy_check", correlation_id = "corr-engine-1");
        let _entered = span.enter();
        assert!(engine::policy::deny_mounts(std::slice::from_ref(&root), &protected_abs).is_err());
        assert!(engine::policy::deny_mounts(std::slice::from_ref(&root), &protected_rel).is_err());
    });

    let rows = read_rows(&logs_dir.join("telemetry.sqlite3"));
    assert_eq!(rows.len(), 2, "expected 2 engine denial events: {rows:?}");
    assert_eq!(rows[0].0, "Warning");
    assert_eq!(rows[0].1, "harness.runtime.engine.policy");
    assert_eq!(rows[0].2.as_deref(), Some("corr-engine-1"));
    assert_eq!(rows[1].0, "Error");
    assert_eq!(rows[1].1, "harness.runtime.engine.policy");
    assert_eq!(rows[1].2.as_deref(), Some("corr-engine-1"));

    let _ = fs::remove_dir_all(&base);
}

#[test]
fn state_saga_logging_levels_and_audit_isolation() {
    let base = temp_dir("state-saga");
    let state_dir = base.join("state");
    let logs_dir = base.join("logs/runtime");
    fs::create_dir_all(&state_dir).expect("create state dir");

    let runtime_db = state_dir.join("runtime.db");
    state::schema::create(&runtime_db).expect("create runtime.db");
    let mut conn = Connection::open(&runtime_db).expect("open runtime.db");

    let mut config = LoggingConfig::default();
    config.minimum_level.default = LogLevel::Information;
    config
        .minimum_level
        .overrides
        .insert("harness.runtime.saga".to_owned(), LogLevel::Debug);
    config.redirect_in_tui = true;

    let (subscriber, _handle, _stats) = build_subscriber_with_options(
        &logs_dir,
        config,
        TelemetryOptions {
            clock: Arc::new(|| 1_792_653_019_972_174),
            extra_secrets: Vec::new(),
            stderr_writer: None,
            include_env_secrets: false,
        },
    );

    tracing::subscriber::with_default(subscriber, || {
        let tx = state::saga::begin(&mut conn).expect("begin saga tx");
        let work = state::saga::BeginStep {
            step_id: "step-work-1",
            saga_id: "saga-1597",
            contour: state::saga::SagaContour::TicketBatch,
            step_name: "implement",
            idempotency_key: "key-work-1",
            payload: &json!({}),
        };
        let state::saga::BeginOutcome::Started(step) =
            state::saga::begin_step(&tx, &work, "2026-12-25T12:00:00Z").expect("begin step")
        else {
            panic!("expected started step");
        };
        let failed =
            state::saga::fail_step(&tx, &step, &json!({"err": "boom"}), "2026-12-25T12:00:01Z")
                .expect("fail step");
        let retried =
            state::saga::retry_forward(&tx, &failed, "2026-12-25T12:00:02Z").expect("retry step");
        let _done = state::saga::complete_step(&tx, &retried, &json!({}), "2026-12-25T12:00:03Z")
            .expect("complete step");

        let audit_before_pivot: i64 = tx
            .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
            .expect("count audit before pivot");
        assert_eq!(
            audit_before_pivot, 0,
            "ordinary saga steps must never write to audit"
        );

        let pivot = state::saga::BeginStep {
            step_id: "step-pivot-1",
            saga_id: "saga-1597",
            contour: state::saga::SagaContour::TicketBatch,
            step_name: "push",
            idempotency_key: "key-pivot-1",
            payload: &json!({}),
        };
        let state::saga::BeginOutcome::Started(pstep) =
            state::saga::begin_step(&tx, &pivot, "2026-12-25T12:00:04Z").expect("begin pivot")
        else {
            panic!("expected started pivot");
        };
        let pdone = state::saga::complete_step(&tx, &pstep, &json!({}), "2026-12-25T12:00:05Z")
            .expect("complete pivot");
        assert!(state::saga::begin_compensation(&tx, &pdone, "2026-12-25T12:00:06Z").is_err());
        tx.commit().expect("commit saga tx");
    });

    let rows: Vec<(String, String, Option<String>, Option<String>)> = {
        let log_conn = Connection::open(logs_dir.join("telemetry.sqlite3")).expect("open log db");
        log_conn
            .prepare(
                "SELECT level, source_context, saga_id, step_id FROM telemetry_logs ORDER BY id ASC",
            )
            .expect("prepare")
            .query_map([], |row| {
                Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?))
            })
            .expect("query")
            .collect::<Result<_, _>>()
            .expect("collect")
    };

    assert!(
        rows.iter().any(|(lvl, ctx, saga, step)| lvl == "Debug"
            && ctx == "harness.runtime.saga.step"
            && saga.as_deref() == Some("saga-1597")
            && step.as_deref() == Some("step-work-1")),
        "expected Debug step event: {rows:?}"
    );
    assert!(
        rows.iter().any(|(lvl, ctx, saga, step)| lvl == "Warning"
            && ctx == "harness.runtime.saga.step"
            && saga.as_deref() == Some("saga-1597")
            && step.as_deref() == Some("step-work-1")),
        "expected Warning fail_step event: {rows:?}"
    );
    assert!(
        rows.iter()
            .any(|(lvl, ctx, saga, step)| lvl == "Information"
                && ctx == "harness.runtime.saga.pivot"
                && saga.as_deref() == Some("saga-1597")
                && step.as_deref() == Some("step-pivot-1")),
        "expected Information pivot event: {rows:?}"
    );
    assert!(
        rows.iter().any(|(lvl, ctx, saga, _)| lvl == "Error"
            && ctx == "harness.runtime.saga.compensation"
            && saga.as_deref() == Some("saga-1597")),
        "expected Error post_pivot_error event: {rows:?}"
    );

    let audit_after_pivot: i64 = conn
        .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
        .expect("count audit after pivot");
    assert_eq!(audit_after_pivot, 1, "only pivot step writes to audit");

    let _ = fs::remove_dir_all(&base);
}

#[test]
fn longest_prefix_segment_boundary_and_secret_redaction_across_all_sinks() {
    use std::io::Write;
    use std::sync::Mutex;

    struct SharedBuf(Arc<Mutex<Vec<u8>>>);
    impl Write for SharedBuf {
        fn write(&mut self, buf: &[u8]) -> std::io::Result<usize> {
            self.0.lock().expect("lock").write(buf)
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    let base = temp_dir("prefix-redact");
    let logs_dir = base.join("logs/runtime");
    let stderr_bytes = Arc::new(Mutex::new(Vec::<u8>::new()));
    let stderr_writer: telemetry::SharedWriter =
        Arc::new(Mutex::new(Box::new(SharedBuf(Arc::clone(&stderr_bytes)))));

    let secret = "super-secret-value-1597-XYZ";
    let mut config = LoggingConfig::default();
    config.minimum_level.default = LogLevel::Information;
    config
        .minimum_level
        .overrides
        .insert("harness.runtime.ipc".to_owned(), LogLevel::Warning);
    config.redirect_in_tui = false;
    config.redact_secrets = true;

    let (subscriber, _handle, _stats) = build_subscriber_with_options(
        &logs_dir,
        config,
        TelemetryOptions {
            clock: Arc::new(|| 1_792_653_019_972_174),
            extra_secrets: vec![secret.to_owned()],
            stderr_writer: Some(stderr_writer),
            include_env_secrets: false,
        },
    );

    tracing::subscriber::with_default(subscriber, || {
        // Must be suppressed by harness.runtime.ipc=Warning.
        tracing::info!(target: "harness.runtime.ipc.session", "suppressed info");
        // Must NOT match harness.runtime.ipc due to dotted segment boundary.
        tracing::info!(target: "harness.runtime.ipc_v2", "allowed ipc_v2 info");
        // Warning containing a secret must be redacted in CLEF, SQLite, and stderr.
        tracing::warn!(
            target: "harness.runtime.ipc.session",
            authorization = format!("Bearer {secret}").as_str(),
            "rejected auth with {secret}"
        );
    });

    let db_rows: Vec<(String, String, String)> = {
        let conn = Connection::open(logs_dir.join("telemetry.sqlite3")).expect("open db");
        conn.prepare("SELECT level, source_context, message FROM telemetry_logs ORDER BY id ASC")
            .expect("prepare")
            .query_map([], |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?)))
            .expect("query")
            .collect::<Result<_, _>>()
            .expect("collect")
    };
    assert!(
        !db_rows
            .iter()
            .any(|(_, ctx, msg)| ctx == "harness.runtime.ipc.session"
                && msg.contains("suppressed")),
        "harness.runtime.ipc.session info should be filtered out: {db_rows:?}"
    );
    assert!(
        db_rows
            .iter()
            .any(|(_, ctx, msg)| ctx == "harness.runtime.ipc_v2" && msg.contains("allowed")),
        "harness.runtime.ipc_v2 must not match harness.runtime.ipc: {db_rows:?}"
    );
    for (_, _, msg) in &db_rows {
        assert!(!msg.contains(secret), "secret leaked into SQLite: {msg}");
    }

    let stderr_text = String::from_utf8(stderr_bytes.lock().expect("lock").clone()).expect("utf8");
    assert!(
        !stderr_text.contains(secret),
        "secret leaked into stderr: {stderr_text}"
    );
    assert!(stderr_text.contains("ipc_v2"));

    let clef_files: Vec<_> = fs::read_dir(&logs_dir)
        .expect("read logs dir")
        .filter_map(Result::ok)
        .filter(|entry| entry.file_name().to_string_lossy().ends_with(".clef.jsonl"))
        .collect();
    assert!(!clef_files.is_empty(), "expected CLEF output file");
    for entry in clef_files {
        let text = fs::read_to_string(entry.path()).expect("read clef");
        assert!(
            !text.contains(secret),
            "secret leaked into CLEF {}: {text}",
            entry.path().display()
        );
    }

    let _ = fs::remove_dir_all(&base);
}
