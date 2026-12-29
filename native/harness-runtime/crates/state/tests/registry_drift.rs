//! The vocabularies of `state::vocabulary` against the shared fixture
//! `fixtures/vocabulary_registry.json`, which `tests/orchestration/test_runtime_store_canonical.py`
//! checks against `vocabulary.rs` and the Python sources: a value that drifts in either language
//! fails a test.

use std::collections::BTreeSet;

use serde_json::{Map, Value, json};
use state::policy::scope_extensions;
use state::vocabulary::{
    APPROVAL_POLICIES, ATTENTION_EVENT_KINDS, ATTENTION_REASONS, ATTENTION_STATE_FIELDS,
    AUTO_DECISION_FIELDS, AUTO_DECISION_KINDS, AUTO_EVIDENCE_BATCH_APPROVE,
    AUTO_EVIDENCE_CARRY_OVER, AUTO_EVIDENCE_CONTINUATION, AUTO_EVIDENCE_DECISION,
    AUTO_EVIDENCE_DISPATCH, AUTO_REPORT_FIELDS, AUTO_STOP_BUDGET_EXHAUSTED, AUTO_STOP_FIELDS,
    AUTO_STOP_INTEGRITY_FAILURE, AUTO_STOP_NO_AUTOMATIC_ROUTE, AUTOPILOT_BUDGET_CEILING_FIELDS,
    AUTOPILOT_FINAL_PR_MODES, AUTOPILOT_ON_TICKET_FAILURE, AUTOPILOT_PLATFORM_BREAKER_FIELDS,
    AUTOPILOT_POLICY_FIELDS, AUTOPILOT_PROFILES, BATCH_KINDS, BATCH_STATES, BATCH_WRITER_ROLES,
    BUGFIX_ADVANCE_FIELDS, BUGFIX_FIELDS, BUGFIX_QA_SCOPES, BUGFIX_REWIND_FIELDS,
    BUGFIX_REWIND_STAGES, BUGFIX_STAGE_MOVES, BUGFIX_STAGES, BUGFIX_TARGET_PREFIXES,
    CARRIED_ITEM_RECORD_FIELDS, CARRIED_ITEM_SOURCES, CLOSED_BATCH_STATES,
    CODE_REVIEW_REQUIRED_RISK_TRIGGERS, CONTEXT_PRESSURE_FIELDS, CONTEXT_TELEMETRY_SOURCES,
    DELETABLE_BATCH_STATES, DISPATCH_STATES, EXTENSION_FIELDS, LOGGING_ENRICH_FIELDS,
    LOGGING_FIELDS, LOGGING_FILE_SINK_FIELDS, LOGGING_LEVELS, LOGGING_MINIMUM_LEVEL_FIELDS,
    LOGGING_SQLITE_SINK_FIELDS, LOGGING_WRITE_TO_SINKS, OPEN_DISPATCH_STATUSES, PIPELINE_ROLES,
    PLAN_FIELDS, PLAN_FIELDS_BEFORE_PIN, PRESERVED_PROGRESS_FIELDS, RECOVERY_EVENT_FIELDS,
    RECOVERY_ROUTES, REQUIRED_GATES, RETRY_REASONS, STARTUP_EVIDENCE_FIELDS,
};

const REGISTRY: &str = include_str!("fixtures/vocabulary_registry.json");

/// Every vocabulary of `state::vocabulary`, by name.
fn vocabularies() -> Vec<(&'static str, &'static [&'static str])> {
    vec![
        ("BATCH_STATES", &BATCH_STATES),
        ("DISPATCH_STATES", &DISPATCH_STATES),
        ("OPEN_DISPATCH_STATUSES", &OPEN_DISPATCH_STATUSES),
        ("CLOSED_BATCH_STATES", &CLOSED_BATCH_STATES),
        ("DELETABLE_BATCH_STATES", &DELETABLE_BATCH_STATES),
        ("BATCH_WRITER_ROLES", &BATCH_WRITER_ROLES),
        ("EXTENSION_FIELDS", &EXTENSION_FIELDS),
        ("RECOVERY_ROUTES", &RECOVERY_ROUTES),
        ("RETRY_REASONS", &RETRY_REASONS),
        ("CONTEXT_TELEMETRY_SOURCES", &CONTEXT_TELEMETRY_SOURCES),
        ("CONTEXT_PRESSURE_FIELDS", &CONTEXT_PRESSURE_FIELDS),
        ("CARRIED_ITEM_RECORD_FIELDS", &CARRIED_ITEM_RECORD_FIELDS),
        ("ATTENTION_REASONS", &ATTENTION_REASONS),
        ("ATTENTION_STATE_FIELDS", &ATTENTION_STATE_FIELDS),
        ("ATTENTION_EVENT_KINDS", &ATTENTION_EVENT_KINDS),
        ("AUTO_DECISION_KINDS", &AUTO_DECISION_KINDS),
        ("AUTO_DECISION_FIELDS", &AUTO_DECISION_FIELDS),
        ("AUTO_EVIDENCE_BATCH_APPROVE", &AUTO_EVIDENCE_BATCH_APPROVE),
        ("AUTO_EVIDENCE_DISPATCH", &AUTO_EVIDENCE_DISPATCH),
        ("AUTO_EVIDENCE_CONTINUATION", &AUTO_EVIDENCE_CONTINUATION),
        ("AUTO_EVIDENCE_DECISION", &AUTO_EVIDENCE_DECISION),
        ("AUTO_EVIDENCE_CARRY_OVER", &AUTO_EVIDENCE_CARRY_OVER),
        ("AUTO_STOP_BUDGET_EXHAUSTED", &AUTO_STOP_BUDGET_EXHAUSTED),
        ("AUTO_STOP_INTEGRITY_FAILURE", &AUTO_STOP_INTEGRITY_FAILURE),
        (
            "AUTO_STOP_NO_AUTOMATIC_ROUTE",
            &AUTO_STOP_NO_AUTOMATIC_ROUTE,
        ),
        ("AUTO_STOP_FIELDS", &AUTO_STOP_FIELDS),
        ("AUTO_REPORT_FIELDS", &AUTO_REPORT_FIELDS),
        ("RECOVERY_EVENT_FIELDS", &RECOVERY_EVENT_FIELDS),
        ("STARTUP_EVIDENCE_FIELDS", &STARTUP_EVIDENCE_FIELDS),
        ("PRESERVED_PROGRESS_FIELDS", &PRESERVED_PROGRESS_FIELDS),
        ("PLAN_FIELDS", &PLAN_FIELDS),
        ("PLAN_FIELDS_BEFORE_PIN", &PLAN_FIELDS_BEFORE_PIN),
        ("PIPELINE_ROLES", &PIPELINE_ROLES),
        ("REQUIRED_GATES", &REQUIRED_GATES),
        ("CARRIED_ITEM_SOURCES", &CARRIED_ITEM_SOURCES),
        ("BATCH_KINDS", &BATCH_KINDS),
        ("BUGFIX_STAGES", &BUGFIX_STAGES),
        ("BUGFIX_REWIND_STAGES", &BUGFIX_REWIND_STAGES),
        ("BUGFIX_QA_SCOPES", &BUGFIX_QA_SCOPES),
        ("BUGFIX_TARGET_PREFIXES", &BUGFIX_TARGET_PREFIXES),
        ("BUGFIX_STAGE_MOVES", &BUGFIX_STAGE_MOVES),
        ("BUGFIX_FIELDS", &BUGFIX_FIELDS),
        ("BUGFIX_ADVANCE_FIELDS", &BUGFIX_ADVANCE_FIELDS),
        ("BUGFIX_REWIND_FIELDS", &BUGFIX_REWIND_FIELDS),
        ("APPROVAL_POLICIES", &APPROVAL_POLICIES),
        ("AUTOPILOT_PROFILES", &AUTOPILOT_PROFILES),
        ("AUTOPILOT_ON_TICKET_FAILURE", &AUTOPILOT_ON_TICKET_FAILURE),
        ("AUTOPILOT_FINAL_PR_MODES", &AUTOPILOT_FINAL_PR_MODES),
        ("AUTOPILOT_POLICY_FIELDS", &AUTOPILOT_POLICY_FIELDS),
        (
            "AUTOPILOT_PLATFORM_BREAKER_FIELDS",
            &AUTOPILOT_PLATFORM_BREAKER_FIELDS,
        ),
        (
            "AUTOPILOT_BUDGET_CEILING_FIELDS",
            &AUTOPILOT_BUDGET_CEILING_FIELDS,
        ),
        (
            "CODE_REVIEW_REQUIRED_RISK_TRIGGERS",
            &CODE_REVIEW_REQUIRED_RISK_TRIGGERS,
        ),
        ("LOGGING_LEVELS", &LOGGING_LEVELS),
        ("LOGGING_ENRICH_FIELDS", &LOGGING_ENRICH_FIELDS),
        ("LOGGING_FIELDS", &LOGGING_FIELDS),
        (
            "LOGGING_MINIMUM_LEVEL_FIELDS",
            &LOGGING_MINIMUM_LEVEL_FIELDS,
        ),
        ("LOGGING_WRITE_TO_SINKS", &LOGGING_WRITE_TO_SINKS),
        ("LOGGING_FILE_SINK_FIELDS", &LOGGING_FILE_SINK_FIELDS),
        ("LOGGING_SQLITE_SINK_FIELDS", &LOGGING_SQLITE_SINK_FIELDS),
    ]
}

/// The vocabularies whose Python source is a set: Rust keeps them sorted.
const SORTED: [&str; 27] = [
    "EXTENSION_FIELDS",
    "CONTEXT_PRESSURE_FIELDS",
    "CARRIED_ITEM_RECORD_FIELDS",
    "ATTENTION_EVENT_KINDS",
    "AUTO_DECISION_FIELDS",
    "AUTO_EVIDENCE_BATCH_APPROVE",
    "AUTO_EVIDENCE_DISPATCH",
    "AUTO_EVIDENCE_CONTINUATION",
    "AUTO_EVIDENCE_DECISION",
    "AUTO_EVIDENCE_CARRY_OVER",
    "AUTO_STOP_FIELDS",
    "AUTO_REPORT_FIELDS",
    "RECOVERY_EVENT_FIELDS",
    "STARTUP_EVIDENCE_FIELDS",
    "PRESERVED_PROGRESS_FIELDS",
    "BUGFIX_FIELDS",
    "BUGFIX_ADVANCE_FIELDS",
    "BUGFIX_REWIND_FIELDS",
    "APPROVAL_POLICIES",
    "AUTOPILOT_POLICY_FIELDS",
    "AUTOPILOT_PLATFORM_BREAKER_FIELDS",
    "AUTOPILOT_BUDGET_CEILING_FIELDS",
    "CODE_REVIEW_REQUIRED_RISK_TRIGGERS",
    "LOGGING_FIELDS",
    "LOGGING_MINIMUM_LEVEL_FIELDS",
    "LOGGING_FILE_SINK_FIELDS",
    "LOGGING_SQLITE_SINK_FIELDS",
];

fn registry() -> Map<String, Value> {
    match serde_json::from_str(REGISTRY).unwrap() {
        Value::Object(registry) => registry,
        other => panic!("the registry is not an object: {other}"),
    }
}

fn set(items: &[&'static str]) -> BTreeSet<&'static str> {
    items.iter().copied().collect()
}

#[test]
fn every_vocabulary_equals_the_shared_registry() {
    let registry = registry();
    let names: BTreeSet<&str> = vocabularies().iter().map(|(name, _)| *name).collect();
    let listed: BTreeSet<&str> = registry.keys().map(String::as_str).collect();
    assert_eq!(
        names, listed,
        "the vocabularies and the registry name other lists"
    );
    for (name, items) in vocabularies() {
        let expected: Vec<&str> = registry[name]
            .as_array()
            .unwrap_or_else(|| panic!("{name} is not a list"))
            .iter()
            .map(|item| item.as_str().unwrap())
            .collect();
        assert_eq!(items, expected.as_slice(), "{name}");
    }
}

#[test]
fn the_vocabularies_keep_their_invariants() {
    assert!(set(&CLOSED_BATCH_STATES).is_subset(&set(&BATCH_STATES)));
    let mut deletable = set(&CLOSED_BATCH_STATES);
    deletable.remove("deleting");
    assert_eq!(set(&DELETABLE_BATCH_STATES), deletable);
    assert!(set(&OPEN_DISPATCH_STATUSES).is_subset(&set(&DISPATCH_STATES)));
    assert!(set(&PLAN_FIELDS_BEFORE_PIN).is_subset(&set(&PLAN_FIELDS)));
    assert_eq!(BATCH_WRITER_ROLES[0], "developer");
    assert!(set(&BATCH_WRITER_ROLES).is_subset(&set(&PIPELINE_ROLES)));
    assert!(set(&BUGFIX_REWIND_STAGES).is_subset(&set(&BUGFIX_STAGES)));
    for (name, items) in vocabularies() {
        assert_eq!(set(items).len(), items.len(), "{name} repeats a value");
        if SORTED.contains(&name) {
            assert!(items.is_sorted(), "{name} is not sorted");
        }
    }
}

fn extension() -> Map<String, Value> {
    let entry = json!({
        "approved_at": "2026-12-15T00:00:00+00:00",
        "approved_by": "operator",
        "approver": "human",
        "dispatch_id": null,
        "extended_at": "2026-12-15T00:00:01+00:00",
        "paths": ["native/**"],
        "reason": "the work needs a path outside the plan",
    });
    let Value::Object(entry) = entry else {
        unreachable!()
    };
    entry
}

fn batch_with(entry: Map<String, Value>) -> Map<String, Value> {
    let Value::Object(batch) = json!({"scope_extensions": [entry]}) else {
        unreachable!()
    };
    batch
}

#[test]
fn a_scope_extension_needs_exactly_the_extension_fields() {
    let entry = extension();
    assert_eq!(
        entry.keys().map(String::as_str).collect::<BTreeSet<_>>(),
        set(&EXTENSION_FIELDS)
    );
    assert_eq!(scope_extensions(&batch_with(entry.clone())), Ok(()));
    for field in EXTENSION_FIELDS {
        let mut short = entry.clone();
        short.remove(field);
        assert!(
            scope_extensions(&batch_with(short)).is_err(),
            "an entry without {field} passes"
        );
    }
    let mut extra = entry;
    extra.insert("extra".to_owned(), json!("x"));
    assert!(scope_extensions(&batch_with(extra)).is_err());
}
