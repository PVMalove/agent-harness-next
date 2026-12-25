// Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
// SPDX-License-Identifier: BUSL-1.1
// Licensed under the Business Source License 1.1 (BSL-1.1).
// Commercial use, sale, or use in commercial application development is strictly
// prohibited without prior written permission from the copyright holder.
// Removing or altering this header is prohibited and voids all license rights.

//! Structured Serilog-style telemetry for `harness-runtime`.
//!
//! Provides a reloadable `EnvFilter` backed by `tracing-subscriber`, structured event types
//! aligned with `harness/console/backend/domain/logs.py`, and runtime configuration handling.

pub mod event;
pub mod file_sink;
pub mod filter;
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
pub use sqlite_sink::{SQLITE_FILENAME, SqliteSinkError, SqliteTelemetrySink};

/// Build a composable `tracing::Subscriber` paired with a live [`TelemetryHandle`].
#[must_use]
pub fn build_subscriber(
    _logs_dir: &Path,
    config: LoggingConfig,
) -> (impl Subscriber, TelemetryHandle) {
    let shared_config = Arc::new(RwLock::new(config.clone()));
    let (filter_layer, reload_handle) = build_filter_layer(&config);
    let subscriber = Registry::default().with(filter_layer);
    let handle = TelemetryHandle::new(reload_handle, shared_config);
    (subscriber, handle)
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
