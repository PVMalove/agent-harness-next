//! Reloadable `EnvFilter` construction and runtime `TelemetryHandle`.

use std::sync::{Arc, RwLock};

use state::orchestration_config::{LogLevel, LoggingConfig};
use tracing_subscriber::filter::EnvFilter;
use tracing_subscriber::registry::Registry;
use tracing_subscriber::reload;

use crate::event::level_rank;

/// Map a Serilog `LogLevel` to the corresponding `tracing_subscriber::EnvFilter` directive.
///
/// `Fatal` maps to `"error"` because `tracing` has no level above `ERROR`; the telemetry layer
/// enforces the exact `Fatal` threshold when resolving overrides.
#[must_use]
pub const fn level_to_filter_str(level: LogLevel) -> &'static str {
    match level {
        LogLevel::Verbose => "trace",
        LogLevel::Debug => "debug",
        LogLevel::Information => "info",
        LogLevel::Warning => "warn",
        LogLevel::Error | LogLevel::Fatal => "error",
    }
}

/// Compute the lowest active threshold across `minimum_level.default` and all overrides so
/// `EnvFilter` never drops an event that a more verbose prefix override would accept.
#[must_use]
pub fn min_enabled_level(config: &LoggingConfig) -> LogLevel {
    let mut lowest = config.minimum_level.default;
    for &override_level in config.minimum_level.overrides.values() {
        if level_rank(override_level) < level_rank(lowest) {
            lowest = override_level;
        }
    }
    lowest
}

/// Build an `EnvFilter` from `HARNESS_LOG`/`RUST_LOG` when explicitly set and valid, otherwise
/// from the minimum enabled level in `config`.
#[must_use]
pub fn build_env_filter(config: &LoggingConfig) -> EnvFilter {
    for key in ["HARNESS_LOG", "RUST_LOG"] {
        if let Ok(value) = std::env::var(key) {
            let trimmed = value.trim();
            if !trimmed.is_empty()
                && let Ok(filter) = EnvFilter::try_new(trimmed)
            {
                return filter;
            }
        }
    }
    EnvFilter::new(level_to_filter_str(min_enabled_level(config)))
}

/// Build a reloadable `EnvFilter` layer paired with its reload handle.
#[must_use]
pub fn build_filter_layer(
    config: &LoggingConfig,
) -> (
    reload::Layer<EnvFilter, Registry>,
    reload::Handle<EnvFilter, Registry>,
) {
    reload::Layer::new(build_env_filter(config))
}

/// Error returned when reloading telemetry filters fails.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ReloadError {
    pub message: String,
}

impl std::fmt::Display for ReloadError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.message)
    }
}

impl std::error::Error for ReloadError {}

/// Live control handle for updating log levels and configuration without restarting the runtime.
#[derive(Clone)]
pub struct TelemetryHandle {
    reload: reload::Handle<EnvFilter, Registry>,
    config: Arc<RwLock<LoggingConfig>>,
}

impl std::fmt::Debug for TelemetryHandle {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("TelemetryHandle").finish_non_exhaustive()
    }
}

impl TelemetryHandle {
    /// Create a handle bound to a reload layer handle and shared config state.
    #[must_use]
    pub fn new(
        reload: reload::Handle<EnvFilter, Registry>,
        config: Arc<RwLock<LoggingConfig>>,
    ) -> Self {
        Self { reload, config }
    }

    /// Snapshot the current effective `LoggingConfig`.
    #[must_use]
    pub fn current_config(&self) -> LoggingConfig {
        self.config
            .read()
            .map(|guard| guard.clone())
            .unwrap_or_else(|poisoned| poisoned.into_inner().clone())
    }

    /// Set the default minimum level (and clear overrides that would be stricter or more verbose
    /// only when requested — here overrides remain intact unless `reload_config` is called).
    ///
    /// # Errors
    /// Returns `ReloadError` if the subscriber reload handle has been dropped.
    pub fn reload_level(&self, level: LogLevel) -> Result<(), ReloadError> {
        let mut next = self.current_config();
        next.minimum_level.default = level;
        let filter = EnvFilter::new(level_to_filter_str(min_enabled_level(&next)));
        self.reload.reload(filter).map_err(|err| ReloadError {
            message: format!("failed to reload telemetry level: {err}"),
        })?;
        match self.config.write() {
            Ok(mut guard) => *guard = next,
            Err(poisoned) => *poisoned.into_inner() = next,
        }
        Ok(())
    }

    /// Replace the active `EnvFilter` using an explicit filter directive string.
    ///
    /// # Errors
    /// Returns `ReloadError` if `directives` cannot be parsed or the handle has been dropped.
    pub fn reload_filter(&self, directives: &str) -> Result<(), ReloadError> {
        let filter = EnvFilter::try_new(directives).map_err(|err| ReloadError {
            message: format!("invalid telemetry filter directive {directives:?}: {err}"),
        })?;
        self.reload.reload(filter).map_err(|err| ReloadError {
            message: format!("failed to reload telemetry filter: {err}"),
        })
    }

    /// Replace the full `LoggingConfig` and recompute the `EnvFilter` threshold atomically.
    ///
    /// # Errors
    /// Returns `ReloadError` if the subscriber reload handle has been dropped.
    pub fn reload_config(&self, next: LoggingConfig) -> Result<(), ReloadError> {
        let filter = EnvFilter::new(level_to_filter_str(min_enabled_level(&next)));
        self.reload.reload(filter).map_err(|err| ReloadError {
            message: format!("failed to reload telemetry config: {err}"),
        })?;
        match self.config.write() {
            Ok(mut guard) => *guard = next,
            Err(poisoned) => *poisoned.into_inner() = next,
        }
        Ok(())
    }
}
