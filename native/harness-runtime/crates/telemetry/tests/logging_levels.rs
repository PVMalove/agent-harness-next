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
