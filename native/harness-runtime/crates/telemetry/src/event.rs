//! Structured log event model aligned with `harness/console/backend/domain/logs.py`
//! and `harness/console/backend/infrastructure/runtime_telemetry.py`.

use std::collections::BTreeMap;

use state::orchestration_config::LogLevel;
use state::time::iso_from_micros;

/// Maximum number of scalar properties stored per event (matches `MAX_PROPERTIES`).
pub const MAX_PROPERTIES: usize = 32;
/// Maximum UTF-8 character count for any single string property value.
pub const MAX_PROPERTY_STRING_CHARS: usize = 1024;
/// Maximum UTF-8 character count for the event message.
pub const MAX_MESSAGE_CHARS: usize = 8192;
/// Fixed `Source` value emitted by `harness-runtime`.
pub const RUNTIME_SOURCE: &str = "runtime";

/// Enrichment fields recognized by the shared Serilog telemetry contract.
pub const ENRICH_FIELDS: [&str; 7] = state::vocabulary::LOGGING_ENRICH_FIELDS;

/// Scalar property value compatible with CLEF JSONL and `properties_json`.
#[derive(Debug, Clone, PartialEq)]
pub enum ScalarValue {
    Null,
    Bool(bool),
    Int(i64),
    UInt(u64),
    Float(f64),
    String(String),
}

impl ScalarValue {
    /// Truncate string values to `max_chars` Unicode scalar values.
    #[must_use]
    pub fn truncate(self, max_chars: usize) -> Self {
        match self {
            Self::String(s) => Self::String(truncate_chars(&s, max_chars)),
            other => other,
        }
    }
}

/// Truncate `text` to at most `max_chars` Unicode scalar values.
#[must_use]
pub fn truncate_chars(text: &str, max_chars: usize) -> String {
    if text.chars().count() <= max_chars {
        return text.to_owned();
    }
    text.chars().take(max_chars).collect()
}

/// Map a `tracing::Level` to the canonical Serilog `LogLevel`.
#[must_use]
pub const fn level_from_tracing(level: tracing::Level) -> LogLevel {
    match level {
        tracing::Level::TRACE => LogLevel::Verbose,
        tracing::Level::DEBUG => LogLevel::Debug,
        tracing::Level::INFO => LogLevel::Information,
        tracing::Level::WARN => LogLevel::Warning,
        tracing::Level::ERROR => LogLevel::Error,
    }
}

/// Numeric rank matching Python `LEVEL_TO_STDLIB`.
#[must_use]
pub const fn level_rank(level: LogLevel) -> u8 {
    match level {
        LogLevel::Verbose => 5,
        LogLevel::Debug => 10,
        LogLevel::Information => 20,
        LogLevel::Warning => 30,
        LogLevel::Error => 40,
        LogLevel::Fatal => 50,
    }
}

/// True when `level` meets or exceeds `minimum`.
#[must_use]
pub const fn is_level_enabled(level: LogLevel, minimum: LogLevel) -> bool {
    level_rank(level) >= level_rank(minimum)
}

/// Format microseconds since the Unix epoch as fixed-width UTC RFC 3339:
/// `YYYY-MM-DDTHH:MM:SS.ffffffZ`.
///
/// Built on `state::time::iso_from_micros` so lexicographic ordering matches chronological order
/// for `WHERE timestamp < ?1` retention pruning.
#[must_use]
pub fn format_utc_rfc3339(micros: i64) -> String {
    let iso = iso_from_micros(micros);
    let body = iso.strip_suffix("+00:00").unwrap_or(&iso);
    if body.len() == 19 {
        format!("{body}.000000Z")
    } else {
        format!("{body}Z")
    }
}

/// Extract compact UTC date key `YYYYMMDD` from microseconds since the Unix epoch.
#[must_use]
pub fn date_key_yyyymmdd(micros: i64) -> String {
    let ts = format_utc_rfc3339(micros);
    if ts.len() >= 10 {
        format!("{}{}{}", &ts[0..4], &ts[5..7], &ts[8..10])
    } else {
        "19700101".to_owned()
    }
}

/// Immutable structured log event produced before redaction and fan-out.
#[derive(Debug, Clone, PartialEq)]
pub struct TelemetryEvent {
    pub timestamp: String,
    pub level: LogLevel,
    pub source_context: String,
    pub message: String,
    pub message_template: Option<String>,
    pub source: &'static str,
    pub correlation_id: Option<String>,
    pub saga_id: Option<String>,
    pub step_id: Option<String>,
    pub epic_id: Option<String>,
    pub batch_id: Option<String>,
    pub dispatch_id: Option<String>,
    pub ticket: Option<String>,
    pub properties: BTreeMap<String, ScalarValue>,
}

impl TelemetryEvent {
    /// Return the value of a named enrichment field if present.
    #[must_use]
    pub fn enrich_field(&self, name: &str) -> Option<&str> {
        match name {
            "correlation_id" => self.correlation_id.as_deref(),
            "saga_id" => self.saga_id.as_deref(),
            "step_id" => self.step_id.as_deref(),
            "epic_id" => self.epic_id.as_deref(),
            "batch_id" => self.batch_id.as_deref(),
            "dispatch_id" => self.dispatch_id.as_deref(),
            "ticket" => self.ticket.as_deref(),
            _ => None,
        }
    }

    /// Set a named enrichment field when `name` is one of `ENRICH_FIELDS`.
    pub fn set_enrich_field(&mut self, name: &str, value: Option<String>) {
        match name {
            "correlation_id" => self.correlation_id = value,
            "saga_id" => self.saga_id = value,
            "step_id" => self.step_id = value,
            "epic_id" => self.epic_id = value,
            "batch_id" => self.batch_id = value,
            "dispatch_id" => self.dispatch_id = value,
            "ticket" => self.ticket = value,
            _ => {}
        }
    }

    /// Format a single human-readable line for stderr output when `redirect_in_tui` is false.
    #[must_use]
    pub fn format_stderr_line(&self) -> String {
        match self.correlation_id.as_deref() {
            Some(corr) if !corr.is_empty() => format!(
                "{} [{}] {} [correlation_id={corr}]: {}\n",
                self.timestamp,
                self.level.as_str(),
                self.source_context,
                self.message
            ),
            _ => format!(
                "{} [{}] {}: {}\n",
                self.timestamp,
                self.level.as_str(),
                self.source_context,
                self.message
            ),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn utc_rfc3339_always_uses_fixed_microseconds_and_z() {
        assert_eq!(format_utc_rfc3339(0), "1970-01-01T00:00:00.000000Z");
        assert_eq!(
            format_utc_rfc3339(1_792_653_019_972_174),
            "2026-10-22T07:10:19.972174Z"
        );
        assert_eq!(date_key_yyyymmdd(1_792_653_019_972_174), "20261022");
    }

    #[test]
    fn level_mapping_and_rank_order() {
        assert!(is_level_enabled(LogLevel::Fatal, LogLevel::Error));
        assert!(is_level_enabled(LogLevel::Error, LogLevel::Warning));
        assert!(!is_level_enabled(LogLevel::Debug, LogLevel::Warning));
        assert_eq!(level_from_tracing(tracing::Level::TRACE), LogLevel::Verbose);
        assert_eq!(level_from_tracing(tracing::Level::DEBUG), LogLevel::Debug);
        assert_eq!(
            level_from_tracing(tracing::Level::INFO),
            LogLevel::Information
        );
        assert_eq!(level_from_tracing(tracing::Level::WARN), LogLevel::Warning);
        assert_eq!(level_from_tracing(tracing::Level::ERROR), LogLevel::Error);
    }
}
