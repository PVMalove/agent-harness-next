use std::fs::{self, File};
use std::io::Write;
use std::mem::DropGuard;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

use engine::argv::QaRun;
use engine::facts::Mode;
use engine::plan::{HostUser, Labels};
use engine::{Answer, Attached, Engine, Kind, Run, Scripted};
use qa::plan::RunPlan;
use qa::runner::{Limits, Runner, record_path, recover};
use rusqlite::Connection;
use serde_json::{Value, json};
use state::orchestration_config::{LogLevel, LoggingConfig};
use telemetry::{SharedWriter, TelemetryOptions, build_subscriber_with_options};

type TempDir = DropGuard<PathBuf, fn(PathBuf)>;

fn remove_dir(dir: PathBuf) {
    let _ = fs::remove_dir_all(dir);
}

fn temp_dir(name: &str) -> TempDir {
    static SEQ: std::sync::atomic::AtomicU64 = std::sync::atomic::AtomicU64::new(0);
    let seq = SEQ.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("qa-levels-{name}-{}-{seq}", std::process::id()));
    let _ = fs::remove_dir_all(&dir);
    fs::create_dir_all(&dir).expect("create temp dir");
    DropGuard::new(dir, remove_dir)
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

struct FailSpawnEngine {
    detail: String,
}

impl Engine for FailSpawnEngine {
    fn kind(&self) -> Kind {
        Kind::Podman
    }
    fn run(&self, _argv: &[String], _timeout: Duration) -> Answer {
        Answer {
            code: Some(0),
            stdout: String::new(),
            stderr: String::new(),
            answered: true,
        }
    }
    fn spawn(
        &self,
        _argv: &[String],
        _stdout: File,
        _stderr: File,
    ) -> Result<Box<dyn Attached>, String> {
        Err(self.detail.clone())
    }
}

fn labels() -> Labels {
    Labels {
        dispatch: "dispatch-qa-1".to_owned(),
        repository: "/work/repo/.git".to_owned(),
        plan_digest: "digest".to_owned(),
        operation: "qa-op-1".to_owned(),
        execution: "qa-op-1".to_owned(),
    }
}

fn single_plan(stage: &str, cmd: &str) -> RunPlan {
    RunPlan::parse(&json!([
        {
            "group": "verify",
            "run_when": "always",
            "stop_on_failure": true,
            "commands": [{"stage_id": stage, "command": cmd}]
        }
    ]))
    .expect("plan")
}

fn limits(timeout_ms: u64) -> Limits {
    Limits {
        command_timeout: Duration::from_millis(timeout_ms),
        stop_grace: Duration::from_secs(1),
        poll: Duration::from_millis(5),
        end_wait: Duration::from_millis(200),
    }
}

type LogRow = (String, String, String, Option<String>, Option<String>);

fn read_log_rows(db_path: &std::path::Path) -> Vec<LogRow> {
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

#[test]
fn qa_runner_failures_timeout_spawn_and_recover_log_warn_or_error_with_redaction() {
    let base = temp_dir("events");
    let logs_dir = base.join("logs/runtime");
    let stderr_buf = Arc::new(Mutex::new(Vec::<u8>::new()));
    let stderr_writer: SharedWriter =
        Arc::new(Mutex::new(Box::new(SharedBuf(Arc::clone(&stderr_buf)))));
    let secret = "qa-runner-secret-token-1597";

    let mut config = LoggingConfig::default();
    config.minimum_level.default = LogLevel::Information;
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
            extra_secrets: vec![secret.to_owned()],
            stderr_writer: Some(stderr_writer),
            include_env_secrets: false,
        },
    );

    let lbls = labels();
    let run = QaRun {
        engine: Kind::Podman,
        base: "harness-qa-1",
        hosts: false,
        environment: &[],
        settings: &[],
        labels: &lbls,
        workdir: "/work",
        mounts: &[],
        image_id: "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        user: HostUser {
            uid: 1000,
            gid: 1000,
        },
        mode: Mode::Rootless,
        selinux: false,
    };

    tracing::subscriber::with_default(subscriber, || {
        let span = tracing::info_span!(
            "qa_test",
            dispatch_id = "dispatch-qa-1",
            batch_id = "batch-qa-1",
            ticket = "#1597",
            correlation_id = "corr-qa-1",
        );
        let _entered = span.enter();

        // 1. Non-zero exit code -> Warning.
        let fail_engine = Scripted::new(Kind::Podman);
        fail_engine.attach(
            &[
                "podman",
                "run",
                "--rm",
                "--init",
                "--pull",
                "never",
                "--name",
                "harness-qa-1-unit",
            ],
            Run::finish("", "boom\n", 7),
        );
        let fail_runner = Runner {
            engine: &fail_engine,
            run: &run,
            directory: &base.join("run-exit"),
            limits: limits(2000),
            junit_dir: None,
        };
        let outcome = fail_runner.run(
            &single_plan("unit", "false"),
            &AtomicBool::new(false),
            |_| {},
        );
        assert!(!outcome.commands[0].passed());

        // 2. Timeout -> Warning.
        let slow_engine = Scripted::new(Kind::Podman);
        slow_engine.attach(
            &[
                "podman",
                "run",
                "--rm",
                "--init",
                "--pull",
                "never",
                "--name",
                "harness-qa-1-slow",
            ],
            Run::until_stopped("", ""),
        );
        let timeout_runner = Runner {
            engine: &slow_engine,
            run: &run,
            directory: &base.join("run-timeout"),
            limits: limits(30),
            junit_dir: None,
        };
        let _ = timeout_runner.run(
            &single_plan("slow", "sleep 5"),
            &AtomicBool::new(false),
            |_| {},
        );

        // 3. Spawn failure containing secret -> Error without secret leak.
        let spawn_err_engine = FailSpawnEngine {
            detail: format!("spawn failed with token={secret}"),
        };
        let spawn_runner = Runner {
            engine: &spawn_err_engine,
            run: &run,
            directory: &base.join("run-spawn"),
            limits: limits(1000),
            junit_dir: None,
        };
        let _ = spawn_runner.run(
            &single_plan("spawn", "echo ok"),
            &AtomicBool::new(false),
            |_| {},
        );

        // 4. Corrupt record during recover -> Error.
        let corrupt_dir = base.join("run-corrupt");
        fs::create_dir_all(&corrupt_dir).expect("create corrupt dir");
        let bad_path = record_path(&corrupt_dir, 0);
        fs::write(&bad_path, "{not-valid-json").expect("write bad record");
        assert!(recover(&single_plan("rec", "echo ok"), &corrupt_dir).is_err());
    });

    let rows = read_log_rows(&logs_dir.join("telemetry.sqlite3"));
    assert!(
        rows.iter().any(|(lvl, ctx, _, disp, corr)| lvl == "Warning"
            && ctx == "harness.runtime.qa.runner"
            && disp.as_deref() == Some("dispatch-qa-1")
            && corr.as_deref() == Some("corr-qa-1")),
        "expected Warning under harness.runtime.qa.runner with span enrich fields: {rows:?}"
    );
    assert!(
        rows.iter()
            .any(|(lvl, ctx, _, _, _)| lvl == "Error" && ctx == "harness.runtime.qa.runner"),
        "expected Error under harness.runtime.qa.runner: {rows:?}"
    );
    assert!(
        !rows
            .iter()
            .any(|(_, ctx, _, _, _)| ctx == "harness.runtime.poll.qa"),
        "harness.runtime.poll.qa must be suppressed by default Warning override: {rows:?}"
    );
    for (_, _, msg, _, _) in &rows {
        assert!(!msg.contains(secret), "secret leaked into SQLite: {msg}");
    }
    let stderr_text = String::from_utf8(stderr_buf.lock().expect("lock").clone()).expect("utf8");
    assert!(
        !stderr_text.contains(secret),
        "secret leaked into stderr: {stderr_text}"
    );
    let clef_files: Vec<_> = fs::read_dir(&logs_dir)
        .expect("read logs dir")
        .filter_map(Result::ok)
        .filter(|e| e.file_name().to_string_lossy().ends_with(".clef.jsonl"))
        .collect();
    assert!(!clef_files.is_empty());
    for entry in clef_files {
        let text = fs::read_to_string(entry.path()).expect("read clef");
        assert!(!text.contains(secret), "secret leaked into CLEF: {text}");
    }
    let _unused: Value = json!({});
    let _ = _unused;
}
