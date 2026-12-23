//! Shared Python/Rust golden parity vectors for `.harness/orchestration.json`
//! (`approval_policy: auto_pilot`, `autopilot_policy`, and `logging`).

use serde_json::Value;
use state::parity::check_orchestration_config_vectors;
use state::validate::validate_orchestration_config;

const FIXTURE: &str = include_str!("fixtures/orchestration_config_parity.json");

#[test]
fn shared_orchestration_config_vectors_match_rust() {
    let document: Value = serde_json::from_str(FIXTURE).expect("valid parity fixture JSON");
    let vectors = document["vectors"]
        .as_array()
        .expect("fixture must contain a vectors array");
    assert!(!vectors.is_empty());
    check_orchestration_config_vectors(vectors).expect("all parity vectors must match");
}

#[test]
fn validate_orchestration_config_mirrors_parity_outcome() {
    let document: Value = serde_json::from_str(FIXTURE).expect("valid parity fixture JSON");
    for vector in document["vectors"].as_array().unwrap() {
        let name = vector["name"].as_str().unwrap_or("unnamed");
        let expect_valid = vector["expect_valid"].as_bool().unwrap_or(false);
        let result = validate_orchestration_config(&vector["config"]);
        assert_eq!(result.is_ok(), expect_valid, "vector {name}: {result:?}");
    }
}
