use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicI64, AtomicU64, Ordering};
use std::sync::{Arc, RwLock};
use std::time::{SystemTime, UNIX_EPOCH};

use rusqlite::{Connection, TransactionBehavior};
use serde_json::Value;
use state::orchestration_config::{FileSinkConfig, LogLevel, LoggingConfig, SqliteSinkConfig};
use tracing::{Event, Subscriber};
use tracing_subscriber::Layer;
use tracing_subscriber::layer::{Context, SubscriberExt};
use tracing_subscriber::registry::Registry;

use telemetry::{
    ClefFileSink, RUNTIME_SOURCE, ScalarValue, SqliteTelemetrySink, TelemetryEvent,
    TelemetryHandle, build_filter_layer, format_utc_rfc3339, is_level_enabled, level_from_tracing,
};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn temp_dir(label: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!(
        "hr-telemetry-{label}-{}-{nanos}-{seq}",
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&path);
    fs::create_dir_all(&path).expect("create temp dir");
    path
}

fn sample_event(ts_micros: i64, level: LogLevel, msg: &str) -> TelemetryEvent {
    let mut properties = BTreeMap::new();
    properties.insert("attempt".to_owned(), ScalarValue::Int(1));
    TelemetryEvent {
        timestamp: format_utc_rfc3339(ts_micros),
        level,
        source_context: "harness.runtime.test".to_owned(),
        message: msg.to_owned(),
        message_template: Some("msg={msg}".to_owned()),
        source: RUNTIME_SOURCE,
        correlation_id: Some("corr-1".to_owned()),
        saga_id: None,
        step_id: None,
        epic_id: None,
        batch_id: None,
        dispatch_id: None,
        ticket: None,
        properties,
    }
}

#[test]
fn clef_file_rotates_and_enforces_retained_files() {
    let dir = temp_dir("clef-rotate");
    let fixed_now = 1_792_653_019_972_174_i64;
    let sink = ClefFileSink::new(
        dir.clone(),
        FileSinkConfig {
            enabled: true,
            max_size: 260,
            max_age: 14,
            retained_files: 3,
        },
    )
    .with_clock(Arc::new(move || fixed_now));

    for idx in 0..12 {
        sink.write(&sample_event(
            fixed_now + idx * 1_000,
            LogLevel::Information,
            &format!("event-number-{idx}-padding-for-rotation-check"),
        ))
        .expect("write clef event");
    }

    let files: Vec<PathBuf> = fs::read_dir(&dir)
        .expect("read dir")
        .filter_map(Result::ok)
        .map(|entry| entry.path())
        .filter(|path| path.to_string_lossy().ends_with(".clef.jsonl"))
        .collect();

    assert!(
        files.len() > 1 && files.len() <= 3,
        "expected 2..=3 rotated files, got {}: {files:?}",
        files.len()
    );

    let mut total_lines = 0usize;
    for path in &files {
        let content = fs::read_to_string(path).expect("read clef file");
        for line in content.lines() {
            let parsed: Value = serde_json::from_str(line).expect("valid CLEF JSON line");
            assert_eq!(parsed["@l"], "Information");
            assert_eq!(parsed["Source"], "runtime");
            assert_eq!(parsed["SourceContext"], "harness.runtime.test");
            assert_eq!(parsed["correlation_id"], "corr-1");
            assert!(parsed["@t"].as_str().is_some_and(|s| s.ends_with('Z')));
            total_lines += 1;
        }
    }
    assert!(total_lines >= 3, "expected retained CLEF events");
    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn sqlite_ring_buffer_evicts_by_max_rows_and_retention_days_without_blocking_runtime_db() {
    let base = temp_dir("sqlite-ring");
    let state_dir = base.join("state");
    let logs_dir = base.join("logs/runtime");
    fs::create_dir_all(&state_dir).expect("create state dir");

    // Open a real runtime.db and hold a write transaction on executions.
    let runtime_db = state_dir.join("runtime.db");
    state::schema::create(&runtime_db).expect("create runtime.db");
    let mut runtime_conn = Connection::open(&runtime_db).expect("open runtime.db");
    let tx = runtime_conn
        .transaction_with_behavior(TransactionBehavior::Immediate)
        .expect("start immediate tx on runtime.db");
    tx.execute_batch("SELECT COUNT(*) FROM executions;")
        .expect("query executions inside tx");

    let base_time = 1_792_653_000_000_000_i64;
    let clock_val = Arc::new(AtomicI64::new(base_time));
    let clock_ref = Arc::clone(&clock_val);
    let max_rows = 5_u64;
    let sink = SqliteTelemetrySink::new(
        logs_dir.clone(),
        SqliteSinkConfig {
            enabled: true,
            retention_days: 1,
            max_rows,
        },
    )
    .with_clock(Arc::new(move || clock_ref.load(Ordering::Relaxed)));

    // Write an outdated event (2 days before base_time).
    let old_ts = base_time - 2 * 86_400_000_000;
    sink.write(&sample_event(old_ts, LogLevel::Warning, "stale-row"))
        .expect("write stale event while runtime.db tx is held");

    // Write max_rows + 10 recent events while runtime.db write transaction stays open.
    for idx in 0..(max_rows + 10) {
        let ts = base_time + i64::try_from(idx).unwrap_or(0) * 1_000;
        sink.write(&sample_event(
            ts,
            LogLevel::Information,
            &format!("recent-{idx}"),
        ))
        .expect("write recent event without blocking runtime.db");
    }

    // Confirm runtime.db transaction commits cleanly without any lock conflict.
    tx.commit().expect("commit runtime.db tx");

    let telemetry_conn =
        Connection::open(logs_dir.join("telemetry.sqlite3")).expect("open telemetry.sqlite3");
    let count: i64 = telemetry_conn
        .query_row("SELECT COUNT(*) FROM telemetry_logs", [], |row| row.get(0))
        .expect("count telemetry_logs");
    let count = u64::try_from(count).expect("non-negative count");
    assert!(
        count <= max_rows,
        "expected <= {max_rows} rows, got {count}"
    );
    let stale_count: i64 = telemetry_conn
        .query_row(
            "SELECT COUNT(*) FROM telemetry_logs WHERE message = 'stale-row'",
            [],
            |row| row.get(0),
        )
        .expect("check stale row");
    assert_eq!(stale_count, 0, "stale row must be evicted");

    // Advance clock by 2 days and trigger prune; old rows expire.
    clock_val.store(base_time + 2 * 86_400_000_000, Ordering::Relaxed);
    sink.prune().expect("prune expired rows");
    let after_expire: i64 = telemetry_conn
        .query_row("SELECT COUNT(*) FROM telemetry_logs", [], |row| row.get(0))
        .expect("count after expire");
    assert_eq!(after_expire, 0, "expired rows must be evicted");

    let audit_count: i64 = runtime_conn
        .query_row("SELECT COUNT(*) FROM audit", [], |row| row.get(0))
        .expect("count audit rows");
    assert_eq!(audit_count, 0, "telemetry must never write to audit");

    let _ = fs::remove_dir_all(&base);
}

struct SinkTestLayer {
    config: Arc<RwLock<LoggingConfig>>,
    file_sink: ClefFileSink,
    sqlite_sink: SqliteTelemetrySink,
    clock: i64,
}

impl<S: Subscriber> Layer<S> for SinkTestLayer {
    fn on_event(&self, event: &Event<'_>, _ctx: Context<'_, S>) {
        let level = level_from_tracing(*event.metadata().level());
        let source_context = event.metadata().target().to_owned();
        let cfg = self.config.read().expect("read config").clone();
        if !is_level_enabled(level, cfg.resolve_level(&source_context)) {
            return;
        }
        struct MsgVisitor(String);
        impl tracing::field::Visit for MsgVisitor {
            fn record_debug(&mut self, field: &tracing::field::Field, value: &dyn std::fmt::Debug) {
                if field.name() == "message" {
                    self.0 = format!("{value:?}");
                }
            }
            fn record_str(&mut self, field: &tracing::field::Field, value: &str) {
                if field.name() == "message" {
                    self.0 = value.to_owned();
                }
            }
        }
        let mut visitor = MsgVisitor(String::new());
        event.record(&mut visitor);
        let te = TelemetryEvent {
            timestamp: format_utc_rfc3339(self.clock),
            level,
            source_context,
            message: visitor.0,
            message_template: None,
            source: RUNTIME_SOURCE,
            correlation_id: None,
            saga_id: None,
            step_id: None,
            epic_id: None,
            batch_id: None,
            dispatch_id: None,
            ticket: None,
            properties: BTreeMap::new(),
        };
        self.file_sink.write(&te).expect("write file sink");
        self.sqlite_sink.write(&te).expect("write sqlite sink");
    }
}

#[test]
fn reload_handle_changes_level_without_restart() {
    let dir = temp_dir("reload-level");
    let fixed_now = 1_792_653_019_972_174_i64;
    let mut config = LoggingConfig::default();
    config.minimum_level.overrides.clear();
    config.minimum_level.default = LogLevel::Warning;

    let shared_config = Arc::new(RwLock::new(config.clone()));
    let (filter_layer, reload_handle) = build_filter_layer(&config);
    let layer = SinkTestLayer {
        config: Arc::clone(&shared_config),
        file_sink: ClefFileSink::new(dir.clone(), config.write_to.file.clone())
            .with_clock(Arc::new(move || fixed_now)),
        sqlite_sink: SqliteTelemetrySink::new(dir.clone(), config.write_to.sqlite.clone())
            .with_clock(Arc::new(move || fixed_now)),
        clock: fixed_now,
    };
    let subscriber = Registry::default().with(filter_layer).with(layer);
    let handle = TelemetryHandle::new(reload_handle, shared_config);

    tracing::subscriber::with_default(subscriber, || {
        tracing::debug!(target: "harness.runtime.reload", "debug-before-reload");
        handle
            .reload_level(LogLevel::Debug)
            .expect("reload to Debug");
        tracing::debug!(target: "harness.runtime.reload", "debug-after-reload");
    });

    let clef_path = dir.join("runtime-20261022.clef.jsonl");
    let clef_content = fs::read_to_string(&clef_path).expect("read clef output");
    assert!(!clef_content.contains("debug-before-reload"));
    assert!(clef_content.contains("debug-after-reload"));

    let conn = Connection::open(dir.join("telemetry.sqlite3")).expect("open sqlite");
    let messages: Vec<String> = conn
        .prepare("SELECT message FROM telemetry_logs ORDER BY id ASC")
        .expect("prepare")
        .query_map([], |row| row.get(0))
        .expect("query")
        .collect::<Result<_, _>>()
        .expect("collect");
    assert_eq!(messages, vec!["debug-after-reload".to_owned()]);

    let _ = fs::remove_dir_all(&dir);
}
