//! Singleton `auto_pilot` daemon lifecycle inside `harness-runtime serve` (ADR 0054).

use std::path::Path;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread::{self, JoinHandle};
use std::time::Duration;

use contracts::ErrorBody;
use state::autopilot::{AUTOPILOT_LOG_TARGET, AutopilotLock};
use state::orchestration_config::parse_orchestration_config;

/// Polling cadence while the embedded daemon waits for the shutdown flag.
const DAEMON_POLL: Duration = Duration::from_millis(25);

/// Handle keeping the singleton lock and background daemon thread alive for the lifetime of `serve`.
pub struct AutopilotDaemon {
    handle: Option<JoinHandle<()>>,
}

impl AutopilotDaemon {
    /// Start the `auto_pilot` daemon if `<repo>/.harness/orchestration.json` selects
    /// `approval_policy == "auto_pilot"`. Returns `Ok(None)` for all other policies.
    ///
    /// # Errors
    /// Returns `ErrorCode::LeaseHeld` if another daemon instance already holds `autopilot.lock`.
    pub fn maybe_start(
        repo: &Path,
        state_dir: &Path,
        stop: Arc<AtomicBool>,
    ) -> Result<Option<Self>, ErrorBody> {
        let config_path = repo.join(".harness").join("orchestration.json");
        let Ok(text) = std::fs::read_to_string(&config_path) else {
            return Ok(None);
        };
        let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) else {
            return Ok(None);
        };
        let Ok(config) = parse_orchestration_config(&value) else {
            return Ok(None);
        };
        if config.approval_policy != "auto_pilot" {
            return Ok(None);
        }

        let lock = AutopilotLock::acquire(state_dir)?;
        let profile = config.autopilot_policy.profile;
        let handle = thread::Builder::new()
            .name("harness-autopilot".to_owned())
            .spawn(move || {
                tracing::info!(
                    target: AUTOPILOT_LOG_TARGET,
                    profile = %profile,
                    lock_file = %lock.path().display(),
                    "auto_pilot daemon started"
                );
                while !stop.load(Ordering::Relaxed) {
                    thread::sleep(DAEMON_POLL);
                }
                tracing::info!(
                    target: AUTOPILOT_LOG_TARGET,
                    profile = %profile,
                    "auto_pilot daemon stopping"
                );
                drop(lock);
            })
            .expect("spawn harness-autopilot thread");
        Ok(Some(Self {
            handle: Some(handle),
        }))
    }

    /// Wait for the background daemon thread to exit and release `autopilot.lock`.
    pub fn join(&mut self) {
        if let Some(handle) = self.handle.take() {
            let _ = handle.join();
        }
    }
}

impl Drop for AutopilotDaemon {
    fn drop(&mut self) {
        self.join();
    }
}
