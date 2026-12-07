//! The skill profile digest of the runtime equals the Python `skill_profile_sha256` (issue #1316).
//! `tests/fixtures/skill_profile_golden.json` holds what Python computes;
//! `tests/orchestration/test_skill_profile_brief.py` checks the same file. The admission check
//! refuses a snapshot that does not hash to the pinned digest in the hook policy refusal format.

mod common;

use contracts::{ErrorBody, ErrorCode, FailureDomain};
use serde_json::{Map, Value, json};
use supervisor::skill_profile;

const GOLDEN: &str = include_str!("fixtures/skill_profile_golden.json");

fn golden() -> Value {
    serde_json::from_str(GOLDEN).unwrap()
}

#[test]
fn the_digest_equals_python() {
    for case in golden()["cases"].as_array().unwrap() {
        let name = &case["name"];

        assert_eq!(
            skill_profile::sha256(&case["snapshot"]).unwrap(),
            case["sha256"],
            "{name}"
        );
    }
}

#[test]
fn the_digest_does_not_depend_on_the_skill_order() {
    let golden = golden();
    let case = golden["cases"]
        .as_array()
        .unwrap()
        .iter()
        .find(|case| case["name"] == "unsorted-skills")
        .unwrap();
    let mut reversed = case["snapshot"].clone();
    reversed["skills"].as_array_mut().unwrap().reverse();

    assert_eq!(skill_profile::sha256(&reversed).unwrap(), case["sha256"]);
}

#[test]
fn a_shape_python_could_not_write_is_refused() {
    for value in golden()["refused"].as_array().unwrap() {
        assert!(
            skill_profile::sha256(value).is_err(),
            "{value} is not refused"
        );
    }
}

/// A brief whose hook policy is pinned and whose approval binds its transition.
fn brief() -> Map<String, Value> {
    let mut brief =
        json!({"dispatch_id": "dispatch-1", "batch_id": "batch-1", "role": "developer"})
            .as_object()
            .cloned()
            .unwrap();
    common::pin_hook_policy(&mut brief, &Value::Null);
    brief
}

fn pinned() -> Map<String, Value> {
    let mut brief = brief();
    let case = &golden()["cases"][0];
    common::pin_skill_profile(&mut brief, &case["snapshot"]);
    brief
}

fn assert_refused(refused: &ErrorBody, binding: &str) {
    assert_eq!(refused.code, ErrorCode::ApprovalMismatch, "{refused:?}");
    assert_eq!(refused.domain, FailureDomain::Policy);
    assert!(!refused.retryable);
    assert_eq!(refused.facts["binding"], binding, "{refused:?}");
    assert!(
        refused.remedy.ends_with("nothing was written"),
        "{refused:?}"
    );
}

#[test]
fn a_brief_without_a_skill_profile_is_admitted() {
    skill_profile::verify(&brief()).unwrap();
}

#[test]
fn a_consistent_brief_is_admitted() {
    let brief = pinned();

    supervisor::hook_policy::verify(&brief).unwrap();
    skill_profile::verify(&brief).unwrap();
}

#[test]
fn a_substituted_snapshot_is_refused() {
    let mut brief = pinned();
    brief["skill_profile"]["skills"][0]["sha256"] = json!("c".repeat(64));

    let refused = skill_profile::verify(&brief).unwrap_err();

    assert_refused(&refused, "skill_profile");
    assert_eq!(refused.facts["pinned"], brief["skill_profile_sha256"]);
    assert!(refused.facts["computed"].is_string(), "{refused:?}");
}

#[test]
fn a_snapshot_of_another_shape_is_refused() {
    let mut brief = pinned();
    brief["skill_profile"]["skills"][0]["path"] = json!(".harness/skills/tdd");

    assert_refused(&skill_profile::verify(&brief).unwrap_err(), "skill_profile");
}

#[test]
fn a_substituted_digest_the_transition_does_not_bind_is_refused() {
    let mut brief = pinned();
    brief.insert("skill_profile_sha256".to_owned(), json!("f".repeat(64)));

    assert_refused(
        &skill_profile::verify(&brief).unwrap_err(),
        "transition.skill_profile_sha256",
    );
}

#[test]
fn a_malformed_or_orphaned_pin_is_refused() {
    let mut brief = pinned();
    brief.insert("skill_profile_sha256".to_owned(), json!("A".repeat(64)));
    assert_refused(
        &skill_profile::verify(&brief).unwrap_err(),
        "skill_profile_sha256",
    );

    let mut brief = pinned();
    brief.remove("skill_profile_sha256");
    assert_refused(
        &skill_profile::verify(&brief).unwrap_err(),
        "skill_profile_sha256",
    );

    let mut brief = pinned();
    brief.remove("skill_profile");
    assert_refused(&skill_profile::verify(&brief).unwrap_err(), "skill_profile");
}
