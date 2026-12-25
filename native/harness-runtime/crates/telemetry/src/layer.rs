//! Unified `tracing_subscriber::Layer` that resolves Serilog minimum-level overrides, enriches
//! events from active spans, redacts secrets once, and fans out to file, SQLite, and optional
//! stderr sinks without ever writing to stdout.

use std::cell::Cell;
use std::collections::BTreeMap;
use std::io::Write;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex, RwLock};

use state::orchestration_config::LoggingConfig;
use state::time::now_micros;
use tracing::field::{Field, Visit};
use tracing::span::{Attributes, Id, Record};
use tracing::{Event, Subscriber};
use tracing_subscriber::Layer;
use tracing_subscriber::layer::Context;
use tracing_subscriber::registry::LookupSpan;

use crate::event::{
    ENRICH_FIELDS, MAX_MESSAGE_CHARS, MAX_PROPERTIES, MAX_PROPERTY_STRING_CHARS, RUNTIME_SOURCE,
    ScalarValue, TelemetryEvent, format_utc_rfc3339, is_level_enabled, level_from_tracing,
    truncate_chars,
};
use crate::file_sink::{ClefFileSink, ClockFn};
use crate::redact::{collect_env_secrets, redact_event};
use crate::sqlite_sink::SqliteTelemetrySink;

thread_local! {
    static IN_TELEMETRY_LAYER: Cell<bool> = const { Cell::new(false) };
}

struct SpanFields {
    fields: BTreeMap<String, ScalarValue>,
}

struct FieldCollector {
    fields: BTreeMap<String, ScalarValue>,
}

impl FieldCollector {
    fn new() -> Self {
        Self {
            fields: BTreeMap::new(),
        }
    }
}

impl Visit for FieldCollector {
    fn record_bool(&mut self, field: &Field, value: bool) {
        self.fields
            .insert(field.name().to_owned(), ScalarValue::Bool(value));
    }

    fn record_i64(&mut self, field: &Field, value: i64) {
        self.fields
            .insert(field.name().to_owned(), ScalarValue::Int(value));
    }

    fn record_u64(&mut self, field: &Field, value: u64) {
        self.fields
            .insert(field.name().to_owned(), ScalarValue::UInt(value));
    }

    fn record_f64(&mut self, field: &Field, value: f64) {
        self.fields
            .insert(field.name().to_owned(), ScalarValue::Float(value));
    }

    fn record_str(&mut self, field: &Field, value: &str) {
        self.fields.insert(
            field.name().to_owned(),
            ScalarValue::String(value.to_owned()),
        );
    }

    fn record_error(&mut self, field: &Field, value: &(dyn std::error::Error + 'static)) {
        self.fields.insert(
            field.name().to_owned(),
            ScalarValue::String(value.to_string()),
        );
    }

    fn record_debug(&mut self, field: &Field, value: &dyn std::fmt::Debug) {
        self.fields.insert(
            field.name().to_owned(),
            ScalarValue::String(format!("{value:?}")),
        );
    }
}

fn scalar_as_string(value: &ScalarValue) -> Option<String> {
    match value {
        ScalarValue::Null => None,
        ScalarValue::Bool(b) => Some(b.to_string()),
        ScalarValue::Int(i) => Some(i.to_string()),
        ScalarValue::UInt(u) => Some(u.to_string()),
        ScalarValue::Float(f) => Some(f.to_string()),
        ScalarValue::String(s) => Some(s.clone()),
    }
}

/// Shared writer handle used for stderr output (or an in-memory buffer in tests).
pub type SharedWriter = Arc<Mutex<Box<dyn Write + Send>>>;

/// Runtime options controlling clocks, extra secret values, and stderr injection.
pub struct TelemetryOptions {
    pub clock: ClockFn,
    pub extra_secrets: Vec<String>,
    pub stderr_writer: Option<SharedWriter>,
    pub include_env_secrets: bool,
}

impl Default for TelemetryOptions {
    fn default() -> Self {
        Self {
            clock: Arc::new(now_micros),
            extra_secrets: Vec::new(),
            stderr_writer: Some(Arc::new(Mutex::new(Box::new(std::io::stderr())))),
            include_env_secrets: true,
        }
    }
}

/// Observability counters exposed for tests and diagnostics.
#[derive(Clone, Debug, Default)]
pub struct TelemetryStats {
    sink_errors: Arc<AtomicU64>,
}

impl TelemetryStats {
    /// Total number of sink write errors absorbed without panicking or stopping the runtime.
    #[must_use]
    pub fn sink_errors(&self) -> u64 {
        self.sink_errors.load(Ordering::Relaxed)
    }

    fn record_error(&self) {
        self.sink_errors.fetch_add(1, Ordering::Relaxed);
    }
}

/// Unified Serilog-style `tracing_subscriber::Layer`.
pub struct TelemetryLayer {
    config: Arc<RwLock<LoggingConfig>>,
    file_sink: Option<ClefFileSink>,
    sqlite_sink: Option<SqliteTelemetrySink>,
    stderr_writer: Option<SharedWriter>,
    extra_secrets: Arc<Vec<String>>,
    clock: ClockFn,
    stats: TelemetryStats,
    fallback_seq: AtomicU64,
    pid: u32,
}

impl TelemetryLayer {
    /// Construct a new `TelemetryLayer` wired to optional file, SQLite, and stderr sinks.
    #[must_use]
    pub fn new(
        config: Arc<RwLock<LoggingConfig>>,
        file_sink: Option<ClefFileSink>,
        sqlite_sink: Option<SqliteTelemetrySink>,
        options: TelemetryOptions,
    ) -> Self {
        let mut secrets = options.extra_secrets;
        if options.include_env_secrets {
            secrets.extend(collect_env_secrets());
        }
        Self {
            config,
            file_sink,
            sqlite_sink,
            stderr_writer: options.stderr_writer,
            extra_secrets: Arc::new(secrets),
            clock: options.clock,
            stats: TelemetryStats::default(),
            fallback_seq: AtomicU64::new(1),
            pid: std::process::id(),
        }
    }

    /// Return a clonable handle to sink error counters.
    #[must_use]
    pub fn stats(&self) -> TelemetryStats {
        self.stats.clone()
    }

    fn next_correlation_id(&self) -> String {
        let seq = self.fallback_seq.fetch_add(1, Ordering::Relaxed);
        format!("rt-{}-{seq}", self.pid)
    }

    fn snapshot_config(&self) -> LoggingConfig {
        self.config
            .read()
            .map(|guard| guard.clone())
            .unwrap_or_else(|poisoned| poisoned.into_inner().clone())
    }

    fn emit_redacted(&self, config: &LoggingConfig, event: &TelemetryEvent) {
        if config.write_to.file.enabled
            && let Some(ref sink) = self.file_sink
            && sink.write(event).is_err()
        {
            self.stats.record_error();
        }
        if config.write_to.sqlite.enabled
            && let Some(ref sink) = self.sqlite_sink
            && sink.write(event).is_err()
        {
            self.stats.record_error();
        }
        if !config.redirect_in_tui
            && let Some(ref writer) = self.stderr_writer
        {
            let line = event.format_stderr_line();
            let mut guard = writer
                .lock()
                .unwrap_or_else(std::sync::PoisonError::into_inner);
            if guard.write_all(line.as_bytes()).is_err() {
                self.stats.record_error();
            }
        }
    }
}

impl<S> Layer<S> for TelemetryLayer
where
    S: Subscriber + for<'a> LookupSpan<'a>,
{
    fn on_new_span(&self, attrs: &Attributes<'_>, id: &Id, ctx: Context<'_, S>) {
        if let Some(span) = ctx.span(id) {
            let mut collector = FieldCollector::new();
            attrs.record(&mut collector);
            span.extensions_mut().insert(SpanFields {
                fields: collector.fields,
            });
        }
    }

    fn on_record(&self, id: &Id, values: &Record<'_>, ctx: Context<'_, S>) {
        if let Some(span) = ctx.span(id) {
            let mut collector = FieldCollector::new();
            values.record(&mut collector);
            let mut exts = span.extensions_mut();
            if let Some(existing) = exts.get_mut::<SpanFields>() {
                for (key, value) in collector.fields {
                    existing.fields.insert(key, value);
                }
            } else {
                exts.insert(SpanFields {
                    fields: collector.fields,
                });
            }
        }
    }

    fn on_event(&self, event: &Event<'_>, ctx: Context<'_, S>) {
        let entered = IN_TELEMETRY_LAYER.with(|flag| {
            if flag.get() {
                false
            } else {
                flag.set(true);
                true
            }
        });
        if !entered {
            return;
        }
        struct Guard;
        impl Drop for Guard {
            fn drop(&mut self) {
                IN_TELEMETRY_LAYER.with(|flag| flag.set(false));
            }
        }
        let _guard = Guard;

        let mut merged = BTreeMap::new();
        if let Some(scope) = ctx.event_scope(event) {
            for span in scope.from_root() {
                let exts = span.extensions();
                if let Some(span_fields) = exts.get::<SpanFields>() {
                    for (key, value) in &span_fields.fields {
                        merged.insert(key.clone(), value.clone());
                    }
                }
            }
        }

        let mut collector = FieldCollector::new();
        event.record(&mut collector);
        for (key, value) in collector.fields {
            merged.insert(key, value);
        }

        let source_context = merged
            .remove("source_context")
            .and_then(|v| scalar_as_string(&v))
            .filter(|s| !s.trim().is_empty())
            .unwrap_or_else(|| event.metadata().target().to_owned());

        let level = level_from_tracing(*event.metadata().level());
        let config = self.snapshot_config();
        let min_level = config.resolve_level(&source_context);
        if !is_level_enabled(level, min_level) {
            return;
        }

        let message = merged
            .remove("message")
            .and_then(|v| scalar_as_string(&v))
            .unwrap_or_default();
        let message_template = merged
            .remove("message_template")
            .and_then(|v| scalar_as_string(&v));

        let mut te = TelemetryEvent {
            timestamp: format_utc_rfc3339((self.clock)()),
            level,
            source_context,
            message: truncate_chars(&message, MAX_MESSAGE_CHARS),
            message_template,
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

        for field in ENRICH_FIELDS {
            let value = merged.remove(field).and_then(|v| scalar_as_string(&v));
            let allowed =
                field == "correlation_id" || config.enrich.iter().any(|name| name == field);
            if allowed {
                te.set_enrich_field(field, value.filter(|s| !s.is_empty()));
            }
        }
        if te.correlation_id.is_none() && config.enrich.iter().any(|name| name == "correlation_id")
        {
            te.correlation_id = Some(self.next_correlation_id());
        }

        for (idx, (key, value)) in merged.into_iter().enumerate() {
            if idx >= MAX_PROPERTIES {
                break;
            }
            te.properties
                .insert(key, value.truncate(MAX_PROPERTY_STRING_CHARS));
        }

        let final_event = if config.redact_secrets {
            redact_event(te, &self.extra_secrets)
        } else {
            te
        };
        self.emit_redacted(&config, &final_event);
    }
}
