// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Structured Serilog-style telemetry for `harness-runtime`.
//!
//! Wires a reloadable `EnvFilter` into a single [`TelemetryLayer`] that resolves Serilog prefix
//! overrides, enriches events from spans, redacts secrets once before any sink, and fans out to
//! rotating CLEF/JSONL files, the dedicated `telemetry.sqlite3` ring-buffer, and optional stderr.

pub mod event;
pub mod file_sink;
pub mod filter;
pub mod layer;
pub mod redact;
pub mod sqlite_sink;

use std::path::Path;
use std::sync::{Arc, RwLock};

use state::orchestration_config::LoggingConfig;
use tracing::Subscriber;
use tracing_subscriber::layer::SubscriberExt;
use tracing_subscriber::registry::Registry;

pub use event::{
    ENRICH_FIELDS, MAX_MESSAGE_CHARS, MAX_PROPERTIES, MAX_PROPERTY_STRING_CHARS, RUNTIME_SOURCE,
    ScalarValue, TelemetryEvent, date_key_yyyymmdd, format_utc_rfc3339, is_level_enabled,
    level_from_tracing, level_rank, truncate_chars,
};
pub use file_sink::{ClefFileSink, ClockFn, FILE_PREFIX, FILE_SUFFIX, format_clef_line};
pub use filter::{
    ReloadError, TelemetryHandle, build_env_filter, build_filter_layer, level_to_filter_str,
    min_enabled_level,
};
pub use layer::{SharedWriter, TelemetryLayer, TelemetryOptions, TelemetryStats};
pub use redact::{REDACTED, collect_env_secrets, is_sensitive_key, redact_event, redact_text};
pub use sqlite_sink::{SQLITE_FILENAME, SqliteSinkError, SqliteTelemetrySink};

/// Repository-relative directory storing runtime CLEF/JSONL files and `telemetry.sqlite3`.
pub const RUNTIME_LOGS_REL: &str = ".harness/.sandboxes/logs/runtime";

/// Build a composable `tracing::Subscriber` paired with a live [`TelemetryHandle`].
#[must_use]
pub fn build_subscriber(
    logs_dir: &Path,
    config: LoggingConfig,
) -> (impl Subscriber, TelemetryHandle) {
    let (subscriber, handle, _stats) =
        build_subscriber_with_options(logs_dir, config, TelemetryOptions::default());
    (subscriber, handle)
}

/// Build a composable `tracing::Subscriber` with injectable clock, secrets, and stderr writer.
#[must_use]
pub fn build_subscriber_with_options(
    logs_dir: &Path,
    config: LoggingConfig,
    options: TelemetryOptions,
) -> (impl Subscriber, TelemetryHandle, TelemetryStats) {
    let shared_config = Arc::new(RwLock::new(config.clone()));
    let (filter_layer, reload_handle) = build_filter_layer(&config);
    let file_sink = Some(
        ClefFileSink::new(logs_dir.to_path_buf(), config.write_to.file.clone())
            .with_clock(Arc::clone(&options.clock)),
    );
    let sqlite_sink = Some(
        SqliteTelemetrySink::new(logs_dir.to_path_buf(), config.write_to.sqlite.clone())
            .with_clock(Arc::clone(&options.clock)),
    );
    let layer = TelemetryLayer::new(Arc::clone(&shared_config), file_sink, sqlite_sink, options);
    let stats = layer.stats();
    let subscriber = Registry::default().with(filter_layer).with(layer);
    let handle = TelemetryHandle::new(reload_handle, shared_config);
    (subscriber, handle, stats)
}

/// Install the global `tracing` subscriber writing to `<repo>/.harness/.sandboxes/logs/runtime`.
///
/// Returns `None` if a global subscriber is already installed.
#[must_use]
pub fn init_global(repo_root: &Path, config: LoggingConfig) -> Option<TelemetryHandle> {
    let logs_dir = repo_root.join(RUNTIME_LOGS_REL);
    let (subscriber, handle) = build_subscriber(&logs_dir, config);
    tracing::subscriber::set_global_default(subscriber)
        .ok()
        .map(|()| handle)
}

#[cfg(test)]
mod tests {
    use super::*;
    use state::orchestration_config::LogLevel;

    #[test]
    fn build_subscriber_supports_live_level_reload() {
        let mut config = LoggingConfig::default();
        config.minimum_level.overrides.clear();
        config.minimum_level.default = LogLevel::Warning;
        config.write_to.file.enabled = false;
        config.write_to.sqlite.enabled = false;

        let (subscriber, handle) = build_subscriber(Path::new("/tmp/unused"), config);
        assert_eq!(
            handle.current_config().minimum_level.default,
            LogLevel::Warning
        );

        tracing::subscriber::with_default(subscriber, || {
            handle
                .reload_level(LogLevel::Debug)
                .expect("reload_level should succeed");
            assert_eq!(
                handle.current_config().minimum_level.default,
                LogLevel::Debug
            );
            handle
                .reload_filter("warn")
                .expect("reload_filter should succeed");
            assert!(handle.reload_filter("invalid=[[").is_err());
        });
    }
}
