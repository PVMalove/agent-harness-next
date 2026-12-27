//! Strict parser, defaults, and longest-prefix level resolver for `.harness/orchestration.json`.
//!
//! Kept isolated from `crate::policy` (`ledger validate`) and `crates/engine/src/policy.rs`
//! (mount policy). Uses only `std`, `serde_json`, `contracts`, and `crate::vocabulary` — never
//! opens SQLite.

use std::collections::{BTreeMap, BTreeSet};

use serde_json::{Map, Value, json};

use crate::vocabulary::{
    APPROVAL_POLICIES, AUTOPILOT_BUDGET_CEILING_FIELDS, AUTOPILOT_FINAL_PR_MODES,
    AUTOPILOT_ON_TICKET_FAILURE, AUTOPILOT_PLATFORM_BREAKER_FIELDS, AUTOPILOT_POLICY_FIELDS,
    AUTOPILOT_PROFILES, CODE_REVIEW_REQUIRED_RISK_TRIGGERS, LOGGING_ENRICH_FIELDS, LOGGING_FIELDS,
    LOGGING_FILE_SINK_FIELDS, LOGGING_LEVELS, LOGGING_MINIMUM_LEVEL_FIELDS,
    LOGGING_SQLITE_SINK_FIELDS, LOGGING_WRITE_TO_SINKS,
};

const HUMAN_APPROVAL_GATES: [&str; 2] = ["trusted", "tty"];

const DEFAULT_LOGGING_OVERRIDES: [(&str, LogLevel); 5] = [
    ("harness.runtime.saga", LogLevel::Debug),
    ("harness.runtime.autopilot", LogLevel::Debug),
    ("harness.runtime.ipc", LogLevel::Warning),
    ("harness.runtime.poll", LogLevel::Warning),
    ("harness.orchestration.poll", LogLevel::Warning),
];

/// Serilog-style log level. Values are case-sensitive PascalCase strings.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum LogLevel {
    Verbose,
    Debug,
    Information,
    Warning,
    Error,
    Fatal,
}

impl LogLevel {
    pub fn parse(value: &str) -> Option<Self> {
        match value {
            "Verbose" => Some(Self::Verbose),
            "Debug" => Some(Self::Debug),
            "Information" => Some(Self::Information),
            "Warning" => Some(Self::Warning),
            "Error" => Some(Self::Error),
            "Fatal" => Some(Self::Fatal),
            _ => None,
        }
    }

    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Verbose => "Verbose",
            Self::Debug => "Debug",
            Self::Information => "Information",
            Self::Warning => "Warning",
            Self::Error => "Error",
            Self::Fatal => "Fatal",
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlatformBreakerConfig {
    pub enabled: bool,
    pub failure_threshold: u64,
    pub window_seconds: u64,
}

impl Default for PlatformBreakerConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            failure_threshold: 3,
            window_seconds: 600,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BudgetCeilingConfig {
    pub max_tickets: u64,
    pub max_total_dispatches: u64,
    pub max_wall_seconds: u64,
}

impl Default for BudgetCeilingConfig {
    fn default() -> Self {
        Self {
            max_tickets: 20,
            max_total_dispatches: 200,
            max_wall_seconds: 28_800,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AutopilotPolicyConfig {
    pub profile: String,
    pub on_ticket_failure: String,
    pub auto_accept_risk_triggers: Vec<String>,
    pub max_fix_chain_steps: u64,
    pub veto_breaker_threshold: u64,
    pub platform_breaker: PlatformBreakerConfig,
    pub final_pr_mode: String,
    pub budget_ceiling: BudgetCeilingConfig,
}

impl Default for AutopilotPolicyConfig {
    fn default() -> Self {
        Self {
            profile: "prod".to_owned(),
            on_ticket_failure: "stop".to_owned(),
            auto_accept_risk_triggers: Vec::new(),
            max_fix_chain_steps: 3,
            veto_breaker_threshold: 3,
            platform_breaker: PlatformBreakerConfig::default(),
            final_pr_mode: "draft".to_owned(),
            budget_ceiling: BudgetCeilingConfig::default(),
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct MinimumLevelConfig {
    pub default: LogLevel,
    pub overrides: BTreeMap<String, LogLevel>,
}

impl Default for MinimumLevelConfig {
    fn default() -> Self {
        let mut overrides = BTreeMap::new();
        for (prefix, level) in DEFAULT_LOGGING_OVERRIDES {
            overrides.insert(prefix.to_owned(), level);
        }
        Self {
            default: LogLevel::Information,
            overrides,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FileSinkConfig {
    pub enabled: bool,
    pub max_size: u64,
    pub max_age: u64,
    pub retained_files: u64,
}

impl Default for FileSinkConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            max_size: 10_485_760,
            max_age: 14,
            retained_files: 10,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SqliteSinkConfig {
    pub enabled: bool,
    pub retention_days: u64,
    pub max_rows: u64,
}

impl Default for SqliteSinkConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            retention_days: 14,
            max_rows: 100_000,
        }
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct WriteToConfig {
    pub file: FileSinkConfig,
    pub sqlite: SqliteSinkConfig,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LoggingConfig {
    pub minimum_level: MinimumLevelConfig,
    pub enrich: Vec<String>,
    pub redact_secrets: bool,
    pub redirect_in_tui: bool,
    pub write_to: WriteToConfig,
}

impl Default for LoggingConfig {
    fn default() -> Self {
        Self {
            minimum_level: MinimumLevelConfig::default(),
            enrich: LOGGING_ENRICH_FIELDS
                .iter()
                .map(|field| (*field).to_owned())
                .collect(),
            redact_secrets: true,
            redirect_in_tui: true,
            write_to: WriteToConfig::default(),
        }
    }
}

impl LoggingConfig {
    /// Resolve the effective log level for `source_context` by longest matching segment prefix.
    ///
    /// A prefix `p` matches iff `source_context == p` or `source_context` starts with `p + "."`.
    /// When no prefix matches, `minimum_level.default` is returned.
    pub fn resolve_level(&self, source_context: &str) -> LogLevel {
        let mut best: Option<(&str, LogLevel)> = None;
        for (prefix, &level) in &self.minimum_level.overrides {
            let matches = source_context == prefix
                || source_context
                    .strip_prefix(prefix.as_str())
                    .is_some_and(|rest| rest.starts_with('.'));
            if matches && best.is_none_or(|(current, _)| prefix.len() > current.len()) {
                best = Some((prefix.as_str(), level));
            }
        }
        best.map_or(self.minimum_level.default, |(_, level)| level)
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OrchestrationConfig {
    pub approval_policy: String,
    pub human_approval_gate: String,
    pub worker_attestation_required: bool,
    pub autopilot_policy: AutopilotPolicyConfig,
    pub logging: LoggingConfig,
}

impl Default for OrchestrationConfig {
    fn default() -> Self {
        Self {
            approval_policy: "manual_all".to_owned(),
            human_approval_gate: "trusted".to_owned(),
            worker_attestation_required: false,
            autopilot_policy: AutopilotPolicyConfig::default(),
            logging: LoggingConfig::default(),
        }
    }
}

/// Exact equivalent of `^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)*$` (rejects trailing `\n`).
pub fn is_valid_source_context(key: &str) -> bool {
    if key.is_empty() {
        return false;
    }
    key.split('.').all(|segment| {
        let mut chars = segment.chars();
        let Some(first) = chars.next() else {
            return false;
        };
        first.is_ascii_alphabetic() && chars.all(|ch| ch.is_ascii_alphanumeric() || ch == '_')
    })
}

fn check_unknown_fields(
    map: &Map<String, Value>,
    allowed: &[&str],
    prefix: &str,
    problems: &mut Vec<String>,
) {
    let mut unknown: Vec<&str> = map
        .keys()
        .map(String::as_str)
        .filter(|key| !allowed.contains(key))
        .collect();
    unknown.sort_unstable();
    if !unknown.is_empty() {
        problems.push(format!(
            "{prefix} has unknown field(s): {} (allowed: {})",
            unknown.join(", "),
            allowed.join(", ")
        ));
    }
}

fn parse_enum<'a>(
    value: &Value,
    allowed: &[&'a str],
    field: &str,
    problems: &mut Vec<String>,
) -> Option<&'a str> {
    if let Some(text) = value.as_str()
        && let Some(&matched) = allowed.iter().find(|&&item| item == text)
    {
        return Some(matched);
    }
    let mut sorted = allowed.to_vec();
    sorted.sort_unstable();
    problems.push(format!(
        "{field} must be one of: {} (got {})",
        sorted.join(", "),
        describe_value(value)
    ));
    None
}

fn describe_value(value: &Value) -> String {
    match value {
        Value::Null => "null".to_owned(),
        Value::Bool(_) => "a boolean".to_owned(),
        Value::Number(n) => format!("number {n}"),
        Value::String(s) => format!("{s:?}"),
        Value::Array(_) => "a list".to_owned(),
        Value::Object(_) => "an object".to_owned(),
    }
}

fn parse_positive_u64(value: &Value, field: &str, problems: &mut Vec<String>) -> Option<u64> {
    if let Some(n) = value.as_u64()
        && n >= 1
    {
        return Some(n);
    }
    problems.push(format!(
        "{field} must be a positive integer (>= 1) (got {})",
        describe_value(value)
    ));
    None
}

fn parse_bool(value: &Value, field: &str, problems: &mut Vec<String>) -> Option<bool> {
    if let Some(b) = value.as_bool() {
        return Some(b);
    }
    problems.push(format!(
        "{field} must be a boolean (got {})",
        describe_value(value)
    ));
    None
}

fn parse_autopilot_policy(value: &Value, problems: &mut Vec<String>) -> AutopilotPolicyConfig {
    let mut config = AutopilotPolicyConfig::default();
    let Some(map) = value.as_object() else {
        problems.push(format!(
            "orchestration autopilot_policy must be an object (got {})",
            describe_value(value)
        ));
        return config;
    };
    check_unknown_fields(
        map,
        &AUTOPILOT_POLICY_FIELDS,
        "orchestration autopilot_policy",
        problems,
    );
    if let Some(v) = map.get("profile")
        && let Some(profile) = parse_enum(
            v,
            &AUTOPILOT_PROFILES,
            "orchestration autopilot_policy.profile",
            problems,
        )
    {
        config.profile = profile.to_owned();
    }
    if let Some(v) = map.get("on_ticket_failure")
        && let Some(action) = parse_enum(
            v,
            &AUTOPILOT_ON_TICKET_FAILURE,
            "orchestration autopilot_policy.on_ticket_failure",
            problems,
        )
    {
        config.on_ticket_failure = action.to_owned();
    }
    if let Some(v) = map.get("final_pr_mode")
        && let Some(mode) = parse_enum(
            v,
            &AUTOPILOT_FINAL_PR_MODES,
            "orchestration autopilot_policy.final_pr_mode",
            problems,
        )
    {
        config.final_pr_mode = mode.to_owned();
    }
    if let Some(v) = map.get("auto_accept_risk_triggers") {
        if let Some(items) = v.as_array() {
            let mut seen = BTreeSet::new();
            let mut out = Vec::with_capacity(items.len());
            for (index, item) in items.iter().enumerate() {
                if let Some(trigger) = parse_enum(
                    item,
                    &CODE_REVIEW_REQUIRED_RISK_TRIGGERS,
                    &format!("orchestration autopilot_policy.auto_accept_risk_triggers[{index}]"),
                    problems,
                ) {
                    if !seen.insert(trigger) {
                        problems.push(format!(
                            "orchestration autopilot_policy.auto_accept_risk_triggers contains duplicate trigger '{trigger}'"
                        ));
                    } else {
                        out.push(trigger.to_owned());
                    }
                }
            }
            config.auto_accept_risk_triggers = out;
        } else {
            problems.push(format!(
                "orchestration autopilot_policy.auto_accept_risk_triggers must be an array of risk trigger strings (got {})",
                describe_value(v)
            ));
        }
    }
    if let Some(v) = map.get("max_fix_chain_steps")
        && let Some(n) = parse_positive_u64(
            v,
            "orchestration autopilot_policy.max_fix_chain_steps",
            problems,
        )
    {
        config.max_fix_chain_steps = n;
    }
    if let Some(v) = map.get("veto_breaker_threshold")
        && let Some(n) = parse_positive_u64(
            v,
            "orchestration autopilot_policy.veto_breaker_threshold",
            problems,
        )
    {
        config.veto_breaker_threshold = n;
    }
    if let Some(v) = map.get("platform_breaker") {
        if let Some(breaker) = v.as_object() {
            check_unknown_fields(
                breaker,
                &AUTOPILOT_PLATFORM_BREAKER_FIELDS,
                "orchestration autopilot_policy.platform_breaker",
                problems,
            );
            if let Some(enabled) = breaker.get("enabled")
                && let Some(b) = parse_bool(
                    enabled,
                    "orchestration autopilot_policy.platform_breaker.enabled",
                    problems,
                )
            {
                config.platform_breaker.enabled = b;
            }
            if let Some(threshold) = breaker.get("failure_threshold")
                && let Some(n) = parse_positive_u64(
                    threshold,
                    "orchestration autopilot_policy.platform_breaker.failure_threshold",
                    problems,
                )
            {
                config.platform_breaker.failure_threshold = n;
            }
            if let Some(window) = breaker.get("window_seconds")
                && let Some(n) = parse_positive_u64(
                    window,
                    "orchestration autopilot_policy.platform_breaker.window_seconds",
                    problems,
                )
            {
                config.platform_breaker.window_seconds = n;
            }
        } else {
            problems.push(format!(
                "orchestration autopilot_policy.platform_breaker must be an object (got {})",
                describe_value(v)
            ));
        }
    }
    if let Some(v) = map.get("budget_ceiling") {
        if let Some(ceiling) = v.as_object() {
            check_unknown_fields(
                ceiling,
                &AUTOPILOT_BUDGET_CEILING_FIELDS,
                "orchestration autopilot_policy.budget_ceiling",
                problems,
            );
            if let Some(max_tickets) = ceiling.get("max_tickets")
                && let Some(n) = parse_positive_u64(
                    max_tickets,
                    "orchestration autopilot_policy.budget_ceiling.max_tickets",
                    problems,
                )
            {
                config.budget_ceiling.max_tickets = n;
            }
            if let Some(max_dispatches) = ceiling.get("max_total_dispatches")
                && let Some(n) = parse_positive_u64(
                    max_dispatches,
                    "orchestration autopilot_policy.budget_ceiling.max_total_dispatches",
                    problems,
                )
            {
                config.budget_ceiling.max_total_dispatches = n;
            }
            if let Some(max_wall) = ceiling.get("max_wall_seconds")
                && let Some(n) = parse_positive_u64(
                    max_wall,
                    "orchestration autopilot_policy.budget_ceiling.max_wall_seconds",
                    problems,
                )
            {
                config.budget_ceiling.max_wall_seconds = n;
            }
        } else {
            problems.push(format!(
                "orchestration autopilot_policy.budget_ceiling must be an object (got {})",
                describe_value(v)
            ));
        }
    }
    config
}

fn parse_log_level(value: &Value, field: &str, problems: &mut Vec<String>) -> Option<LogLevel> {
    if let Some(text) = parse_enum(value, &LOGGING_LEVELS, field, problems) {
        return LogLevel::parse(text);
    }
    None
}

fn parse_logging_config(value: &Value, problems: &mut Vec<String>) -> LoggingConfig {
    let mut config = LoggingConfig::default();
    let Some(map) = value.as_object() else {
        problems.push(format!(
            "orchestration logging must be an object (got {})",
            describe_value(value)
        ));
        return config;
    };
    check_unknown_fields(map, &LOGGING_FIELDS, "orchestration logging", problems);
    if let Some(v) = map.get("minimum_level") {
        if let Some(min_map) = v.as_object() {
            check_unknown_fields(
                min_map,
                &LOGGING_MINIMUM_LEVEL_FIELDS,
                "orchestration logging.minimum_level",
                problems,
            );
            if let Some(default_val) = min_map.get("default")
                && let Some(level) = parse_log_level(
                    default_val,
                    "orchestration logging.minimum_level.default",
                    problems,
                )
            {
                config.minimum_level.default = level;
            }
            if let Some(override_val) = min_map.get("override") {
                if let Some(override_map) = override_val.as_object() {
                    for (ctx, level_val) in override_map {
                        if !is_valid_source_context(ctx) {
                            problems.push(format!(
                                "orchestration logging.minimum_level.override has invalid source_context key {ctx:?}; expected dot-separated identifier segments matching ^[A-Za-z][A-Za-z0-9_]*(?:\\.[A-Za-z][A-Za-z0-9_]*)*$"
                            ));
                        }
                        if let Some(level) = parse_log_level(
                            level_val,
                            &format!("orchestration logging.minimum_level.override.{ctx}"),
                            problems,
                        ) {
                            config.minimum_level.overrides.insert(ctx.clone(), level);
                        }
                    }
                } else {
                    problems.push(format!(
                        "orchestration logging.minimum_level.override must be an object (got {})",
                        describe_value(override_val)
                    ));
                }
            }
        } else {
            problems.push(format!(
                "orchestration logging.minimum_level must be an object (got {})",
                describe_value(v)
            ));
        }
    }
    if let Some(v) = map.get("enrich") {
        if let Some(items) = v.as_array() {
            let mut seen = BTreeSet::new();
            let mut out = Vec::with_capacity(items.len());
            for (index, item) in items.iter().enumerate() {
                if let Some(field) = parse_enum(
                    item,
                    &LOGGING_ENRICH_FIELDS,
                    &format!("orchestration logging.enrich[{index}]"),
                    problems,
                ) {
                    if !seen.insert(field) {
                        problems.push(format!(
                            "orchestration logging.enrich contains duplicate field '{field}'"
                        ));
                    } else {
                        out.push(field.to_owned());
                    }
                }
            }
            config.enrich = out;
        } else {
            problems.push(format!(
                "orchestration logging.enrich must be an array of enrich field strings (got {})",
                describe_value(v)
            ));
        }
    }
    if let Some(v) = map.get("redact_secrets")
        && let Some(b) = parse_bool(v, "orchestration logging.redact_secrets", problems)
    {
        config.redact_secrets = b;
    }
    if let Some(v) = map.get("redirect_in_tui")
        && let Some(b) = parse_bool(v, "orchestration logging.redirect_in_tui", problems)
    {
        config.redirect_in_tui = b;
    }
    if let Some(v) = map.get("write_to") {
        if let Some(write_to) = v.as_object() {
            let mut unknown_sinks: Vec<&str> = write_to
                .keys()
                .map(String::as_str)
                .filter(|key| !LOGGING_WRITE_TO_SINKS.contains(key))
                .collect();
            unknown_sinks.sort_unstable();
            if !unknown_sinks.is_empty() {
                problems.push(format!(
                    "orchestration logging.write_to has unknown sink(s): {} (allowed: {})",
                    unknown_sinks.join(", "),
                    LOGGING_WRITE_TO_SINKS.join(", ")
                ));
            }
            if let Some(file_val) = write_to.get("file") {
                if let Some(file_map) = file_val.as_object() {
                    check_unknown_fields(
                        file_map,
                        &LOGGING_FILE_SINK_FIELDS,
                        "orchestration logging.write_to.file",
                        problems,
                    );
                    if let Some(enabled) = file_map.get("enabled")
                        && let Some(b) = parse_bool(
                            enabled,
                            "orchestration logging.write_to.file.enabled",
                            problems,
                        )
                    {
                        config.write_to.file.enabled = b;
                    }
                    if let Some(max_size) = file_map.get("max_size")
                        && let Some(n) = parse_positive_u64(
                            max_size,
                            "orchestration logging.write_to.file.max_size",
                            problems,
                        )
                    {
                        config.write_to.file.max_size = n;
                    }
                    if let Some(max_age) = file_map.get("max_age")
                        && let Some(n) = parse_positive_u64(
                            max_age,
                            "orchestration logging.write_to.file.max_age",
                            problems,
                        )
                    {
                        config.write_to.file.max_age = n;
                    }
                    if let Some(retained) = file_map.get("retained_files")
                        && let Some(n) = parse_positive_u64(
                            retained,
                            "orchestration logging.write_to.file.retained_files",
                            problems,
                        )
                    {
                        config.write_to.file.retained_files = n;
                    }
                } else {
                    problems.push(format!(
                        "orchestration logging.write_to.file must be an object (got {})",
                        describe_value(file_val)
                    ));
                }
            }
            if let Some(sqlite_val) = write_to.get("sqlite") {
                if let Some(sqlite_map) = sqlite_val.as_object() {
                    check_unknown_fields(
                        sqlite_map,
                        &LOGGING_SQLITE_SINK_FIELDS,
                        "orchestration logging.write_to.sqlite",
                        problems,
                    );
                    if let Some(enabled) = sqlite_map.get("enabled")
                        && let Some(b) = parse_bool(
                            enabled,
                            "orchestration logging.write_to.sqlite.enabled",
                            problems,
                        )
                    {
                        config.write_to.sqlite.enabled = b;
                    }
                    if let Some(retention_days) = sqlite_map.get("retention_days")
                        && let Some(n) = parse_positive_u64(
                            retention_days,
                            "orchestration logging.write_to.sqlite.retention_days",
                            problems,
                        )
                    {
                        config.write_to.sqlite.retention_days = n;
                    }
                    if let Some(max_rows) = sqlite_map.get("max_rows")
                        && let Some(n) = parse_positive_u64(
                            max_rows,
                            "orchestration logging.write_to.sqlite.max_rows",
                            problems,
                        )
                    {
                        config.write_to.sqlite.max_rows = n;
                    }
                } else {
                    problems.push(format!(
                        "orchestration logging.write_to.sqlite must be an object (got {})",
                        describe_value(sqlite_val)
                    ));
                }
            }
        } else {
            problems.push(format!(
                "orchestration logging.write_to must be an object (got {})",
                describe_value(v)
            ));
        }
    }
    config
}

/// Parse and strictly validate the `approval_policy`, `autopilot_policy`, and `logging` sections
/// of `.harness/orchestration.json`.
pub fn parse_orchestration_config(value: &Value) -> Result<OrchestrationConfig, Vec<String>> {
    let mut problems = Vec::new();
    let Some(map) = value.as_object() else {
        return Err(vec![format!(
            "orchestration configuration must be an object (got {})",
            describe_value(value)
        )]);
    };
    let mut config = OrchestrationConfig::default();
    if let Some(v) = map.get("approval_policy")
        && let Some(policy) = parse_enum(
            v,
            &APPROVAL_POLICIES,
            "orchestration approval_policy",
            &mut problems,
        )
    {
        config.approval_policy = policy.to_owned();
    }
    if let Some(v) = map.get("human_approval_gate")
        && let Some(gate) = parse_enum(
            v,
            &HUMAN_APPROVAL_GATES,
            "orchestration human_approval_gate",
            &mut problems,
        )
    {
        config.human_approval_gate = gate.to_owned();
    }
    if let Some(v) = map.get("worker_attestation_required")
        && let Some(required) = parse_bool(
            v,
            "orchestration worker_attestation_required",
            &mut problems,
        )
    {
        config.worker_attestation_required = required;
    }
    if matches!(config.approval_policy.as_str(), "auto" | "auto_pilot") {
        if config.human_approval_gate == "tty" {
            problems.push(format!(
                "orchestration approval_policy '{}' cannot be combined with human_approval_gate 'tty'",
                config.approval_policy
            ));
        }
        if !config.worker_attestation_required {
            problems.push(format!(
                "orchestration approval_policy '{}' requires worker_attestation_required true",
                config.approval_policy
            ));
        }
    }
    if let Some(v) = map.get("autopilot_policy") {
        config.autopilot_policy = parse_autopilot_policy(v, &mut problems);
    }
    if let Some(v) = map.get("logging") {
        config.logging = parse_logging_config(v, &mut problems);
    }
    if problems.is_empty() {
        Ok(config)
    } else {
        Err(problems)
    }
}

pub fn autopilot_policy_to_json(policy: &AutopilotPolicyConfig) -> Value {
    json!({
        "profile": policy.profile,
        "on_ticket_failure": policy.on_ticket_failure,
        "auto_accept_risk_triggers": policy.auto_accept_risk_triggers,
        "max_fix_chain_steps": policy.max_fix_chain_steps,
        "veto_breaker_threshold": policy.veto_breaker_threshold,
        "platform_breaker": {
            "enabled": policy.platform_breaker.enabled,
            "failure_threshold": policy.platform_breaker.failure_threshold,
            "window_seconds": policy.platform_breaker.window_seconds,
        },
        "final_pr_mode": policy.final_pr_mode,
        "budget_ceiling": {
            "max_tickets": policy.budget_ceiling.max_tickets,
            "max_total_dispatches": policy.budget_ceiling.max_total_dispatches,
            "max_wall_seconds": policy.budget_ceiling.max_wall_seconds,
        },
    })
}

pub fn logging_to_json(logging: &LoggingConfig) -> Value {
    let mut overrides = Map::new();
    for (prefix, level) in &logging.minimum_level.overrides {
        overrides.insert(prefix.clone(), Value::String(level.as_str().to_owned()));
    }
    json!({
        "minimum_level": {
            "default": logging.minimum_level.default.as_str(),
            "override": overrides,
        },
        "enrich": logging.enrich,
        "redact_secrets": logging.redact_secrets,
        "redirect_in_tui": logging.redirect_in_tui,
        "write_to": {
            "file": {
                "enabled": logging.write_to.file.enabled,
                "max_size": logging.write_to.file.max_size,
                "max_age": logging.write_to.file.max_age,
                "retained_files": logging.write_to.file.retained_files,
            },
            "sqlite": {
                "enabled": logging.write_to.sqlite.enabled,
                "retention_days": logging.write_to.sqlite.retention_days,
                "max_rows": logging.write_to.sqlite.max_rows,
            },
        },
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn legacy_config_gets_documented_defaults() {
        let cfg = parse_orchestration_config(&json!({})).expect("defaults must parse");
        assert_eq!(cfg.approval_policy, "manual_all");
        assert_eq!(cfg.autopilot_policy, AutopilotPolicyConfig::default());
        assert_eq!(cfg.logging, LoggingConfig::default());
        assert_eq!(cfg.logging.minimum_level.default, LogLevel::Information);
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.saga"),
            LogLevel::Debug
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.autopilot"),
            LogLevel::Debug
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.ipc"),
            LogLevel::Warning
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.poll"),
            LogLevel::Warning
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.orchestration.poll"),
            LogLevel::Warning
        );
    }

    #[test]
    fn longest_prefix_respects_segment_boundaries() {
        let cfg = parse_orchestration_config(&json!({
            "logging": {
                "minimum_level": {
                    "default": "Warning",
                    "override": {
                        "harness.runtime": "Information",
                        "harness.runtime.saga": "Verbose",
                        "harness.runtime.saga.tx": "Error",
                    }
                }
            }
        }))
        .expect("valid logging config");
        assert_eq!(
            cfg.logging.resolve_level("harness.other"),
            LogLevel::Warning
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.other"),
            LogLevel::Information
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.saga"),
            LogLevel::Verbose
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.saga.tx"),
            LogLevel::Error
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.saga.tx.commit"),
            LogLevel::Error
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.saga.tx2"),
            LogLevel::Verbose
        );
        assert_eq!(
            cfg.logging.resolve_level("harness.runtime.ipc_v2"),
            LogLevel::Information
        );
    }

    #[test]
    fn rejects_floats_bools_zero_and_unknown_sinks() {
        for bad in [
            json!({"autopilot_policy": {"max_fix_chain_steps": 1.0}}),
            json!({"autopilot_policy": {"max_fix_chain_steps": 1.5}}),
            json!({"autopilot_policy": {"max_fix_chain_steps": true}}),
            json!({"autopilot_policy": {"max_fix_chain_steps": 0}}),
            json!({"autopilot_policy": {"unknown_key": 1}}),
            json!({"logging": {"minimum_level": {"default": "debug"}}}),
            json!({"logging": {"minimum_level": {"default": "Trace"}}}),
            json!({"logging": {"minimum_level": {"override": {"harness.runtime.saga\n": "Debug"}}}}),
            json!({"logging": {"write_to": {"seq": {}}}}),
            json!({"logging": {"write_to": {"otlp": {}}}}),
            json!({"logging": {"write_to": {"file": {"max_size": 0}}}}),
            json!({"logging": {"write_to": {"sqlite": {"max_rows": 0}}}}),
            json!({"approval_policy": "auto_pilot"}),
            json!({"approval_policy": "auto_pilot", "worker_attestation_required": true, "human_approval_gate": "tty"}),
        ] {
            assert!(
                parse_orchestration_config(&bad).is_err(),
                "expected error for {bad}"
            );
        }
    }

    #[test]
    fn source_context_validation_rejects_trailing_newline() {
        assert!(is_valid_source_context("harness.runtime.saga"));
        assert!(is_valid_source_context("A1_b.C2"));
        assert!(!is_valid_source_context(""));
        assert!(!is_valid_source_context("harness..saga"));
        assert!(!is_valid_source_context("1bad.name"));
        assert!(!is_valid_source_context("harness.runtime.saga\n"));
    }
}
