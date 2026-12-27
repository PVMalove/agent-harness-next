use std::fs;
use std::io::{self, Write};
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};

use rusqlite::Connection;
use serde_json::Value;
use state::orchestration_config::{LogLevel, LoggingConfig};
use telemetry::{REDACTED, TelemetryOptions, build_subscriber_with_options};

static COUNTER: AtomicU64 = AtomicU64::new(0);

fn temp_dir(label: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let seq = COUNTER.fetch_add(1, Ordering::Relaxed);
    let path = std::env::temp_dir().join(format!(
        "hr-telemetry-redact-{label}-{}-{nanos}-{seq}",
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&path);
    fs::create_dir_all(&path).expect("create temp dir");
    path
}

#[derive(Clone, Default)]
struct CaptureWriter {
    buf: Arc<Mutex<Vec<u8>>>,
}

impl CaptureWriter {
    fn contents(&self) -> String {
        let guard = self.buf.lock().expect("lock buf");
        String::from_utf8_lossy(&guard).into_owned()
    }
}

impl Write for CaptureWriter {
    fn write(&mut self, data: &[u8]) -> io::Result<usize> {
        self.buf.lock().expect("lock buf").extend_from_slice(data);
        Ok(data.len())
    }

    fn flush(&mut self) -> io::Result<()> {
        Ok(())
    }
}

#[test]
fn secret_in_parameters_and_error_is_redacted_before_all_sinks() {
    let dir = temp_dir("all-sinks");
    let fixed_now = 1_792_653_019_972_174_i64;
    let secret = "TEST_SECRET_DO_NOT_LEAK_987654";
    let bearer_secret = "bearer_value_xyz987";
    let gh_secret = "ghp_1234567890abcdefghijklmnop";

    let mut config = LoggingConfig::default();
    config.minimum_level.overrides.clear();
    config.minimum_level.default = LogLevel::Debug;
    config.redact_secrets = true;
    config.redirect_in_tui = true;

    let captured = CaptureWriter::default();
    let writer_for_layer = captured.clone();
    let options = TelemetryOptions {
        clock: Arc::new(move || fixed_now),
        extra_secrets: vec![secret.to_owned()],
        stderr_writer: Some(Arc::new(Mutex::new(Box::new(writer_for_layer)))),
        include_env_secrets: false,
    };

    let (subscriber, _handle, stats) = build_subscriber_with_options(&dir, config, options);
    tracing::subscriber::with_default(subscriber, || {
        let err = io::Error::other(format!(
            "upstream failed with Authorization: Bearer {bearer_secret} and {secret}"
        ));
        tracing::error!(
            target: "harness.runtime.auth",
            token = gh_secret,
            password = secret,
            custom_param = %format!("wrapped={secret}"),
            error = %err,
            "request failed using token={secret}"
        );
    });
    assert_eq!(stats.sink_errors(), 0);
    assert!(
        captured.contents().is_empty(),
        "redirect_in_tui=true must suppress stderr"
    );

    // Check CLEF file output.
    let clef_path = dir.join("runtime-20261022.clef.jsonl");
    let clef = fs::read_to_string(&clef_path).expect("read clef file");
    for needle in [secret, bearer_secret, gh_secret] {
        assert!(!clef.contains(needle), "secret leaked into CLEF: {clef}");
    }
    assert!(clef.contains(REDACTED), "expected <redacted> in CLEF");
    let parsed: Value = serde_json::from_str(clef.trim()).expect("valid JSON");
    assert_eq!(parsed["token"], REDACTED);
    assert_eq!(parsed["password"], REDACTED);

    // Check SQLite telemetry_logs table.
    let conn = Connection::open(dir.join("telemetry.sqlite3")).expect("open sqlite");
    let (message, props_json): (String, String) = conn
        .query_row(
            "SELECT message, properties_json FROM telemetry_logs ORDER BY id DESC LIMIT 1",
            [],
            |row| Ok((row.get(0)?, row.get(1)?)),
        )
        .expect("query telemetry_logs");
    for needle in [secret, bearer_secret, gh_secret] {
        assert!(
            !message.contains(needle),
            "secret leaked into message: {message}"
        );
        assert!(
            !props_json.contains(needle),
            "secret leaked into properties_json: {props_json}"
        );
    }
    assert!(message.contains(REDACTED));
    assert!(props_json.contains(REDACTED));

    let _ = fs::remove_dir_all(&dir);
}

#[test]
fn redirect_in_tui_suppresses_stderr_and_never_writes_stdout() {
    let fixed_now = 1_792_653_019_972_174_i64;
    let secret = "STDERR_SECRET_TOKEN_112233";

    // Case 1: redirect_in_tui = true -> stderr writer receives nothing.
    let dir_suppressed = temp_dir("tui-on");
    let mut cfg_on = LoggingConfig::default();
    cfg_on.minimum_level.overrides.clear();
    cfg_on.minimum_level.default = LogLevel::Information;
    cfg_on.redirect_in_tui = true;
    let buf_on = CaptureWriter::default();
    let (sub_on, _h1, _s1) = build_subscriber_with_options(
        &dir_suppressed,
        cfg_on,
        TelemetryOptions {
            clock: Arc::new(move || fixed_now),
            extra_secrets: vec![secret.to_owned()],
            stderr_writer: Some(Arc::new(Mutex::new(Box::new(buf_on.clone())))),
            include_env_secrets: false,
        },
    );
    tracing::subscriber::with_default(sub_on, || {
        tracing::warn!(target: "harness.runtime.tui", "tui-event {secret}");
    });
    assert!(buf_on.contents().is_empty());

    // Case 2: redirect_in_tui = false -> stderr writer receives redacted line.
    let dir_visible = temp_dir("tui-off");
    let mut cfg_off = LoggingConfig::default();
    cfg_off.minimum_level.overrides.clear();
    cfg_off.minimum_level.default = LogLevel::Information;
    cfg_off.redirect_in_tui = false;
    let buf_off = CaptureWriter::default();
    let (sub_off, _h2, _s2) = build_subscriber_with_options(
        &dir_visible,
        cfg_off,
        TelemetryOptions {
            clock: Arc::new(move || fixed_now),
            extra_secrets: vec![secret.to_owned()],
            stderr_writer: Some(Arc::new(Mutex::new(Box::new(buf_off.clone())))),
            include_env_secrets: false,
        },
    );
    tracing::subscriber::with_default(sub_off, || {
        tracing::warn!(target: "harness.runtime.tui", "tui-event {secret}");
    });
    let stderr_out = buf_off.contents();
    assert!(
        !stderr_out.is_empty(),
        "expected stderr output when redirect_in_tui=false"
    );
    assert!(
        !stderr_out.contains(secret),
        "secret leaked into stderr: {stderr_out}"
    );
    assert!(stderr_out.contains(REDACTED));

    let _ = fs::remove_dir_all(&dir_suppressed);
    let _ = fs::remove_dir_all(&dir_visible);
}
