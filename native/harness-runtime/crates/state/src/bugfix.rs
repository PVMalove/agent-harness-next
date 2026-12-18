//! The bugfix batch (ADR 0052, section 1): its shape, its stage machine and its binding to the
//! immutable plan. `harness/orchestration/ledger/state_machine.py` (`BugfixStageMachine`) and
//! `ledger/records.py` hold the same rules; a batch without `kind` passes every check unchanged.

use serde_json::{Map, Value};

use crate::vocabulary::{
    BATCH_KINDS, BUGFIX_ADVANCE_FIELDS, BUGFIX_FIELDS, BUGFIX_HOTFIX_TARGET_PREFIX,
    BUGFIX_QA_SCOPES, BUGFIX_REWIND_FIELDS, BUGFIX_REWIND_STAGES, BUGFIX_STAGES,
    BUGFIX_TARGET_PREFIXES, CLOSED_BATCH_STATES,
};

type Object = Map<String, Value>;
/// A failed check names what is wrong, in the words of the Python validator.
type Check = std::result::Result<(), String>;

/// The fields a bugfix batch names together, or an ordinary batch none of.
const BUGFIX_RECORD_FIELDS: [&str; 3] = ["kind", "bugfix", "bugfix_stage"];

fn fail<T>(message: impl Into<String>) -> std::result::Result<T, String> {
    Err(message.into())
}

/// Whether `target` is a branch of `BUGFIX_TARGET_PREFIXES` with a name after its prefix.
pub fn valid_target(target: &str) -> bool {
    BUGFIX_TARGET_PREFIXES.iter().any(|prefix| {
        target
            .strip_prefix(prefix)
            .is_some_and(|rest| !rest.is_empty())
    })
}

/// The stages of a bugfix batch for `target`: a hotfix passes `release-gate`, a bug stops before.
pub fn stages(target: &str) -> &'static [&'static str] {
    if target.starts_with(BUGFIX_HOTFIX_TARGET_PREFIX) {
        &BUGFIX_STAGES
    } else {
        &BUGFIX_STAGES[..BUGFIX_STAGES.len() - 1]
    }
}

/// `advance` to the next stage of `target`, or `rewind` to an earlier stage of
/// `BUGFIX_REWIND_STAGES`; any other move is refused.
///
/// # Errors
/// The move the stages of `target` do not allow.
pub fn stage_move(from: &str, to: &str, target: &str) -> std::result::Result<&'static str, String> {
    let order = stages(target);
    let position = |stage: &str| order.iter().position(|found| *found == stage);
    let (Some(from_index), Some(to_index)) = (position(from), position(to)) else {
        return fail(format!(
            "bugfix_stage cannot move from {from:?} to {to:?} for the target {target:?}"
        ));
    };
    if to_index == from_index + 1 {
        return Ok("advance");
    }
    if to_index < from_index && BUGFIX_REWIND_STAGES.contains(&to) {
        return Ok("rewind");
    }
    fail(format!(
        "bugfix_stage cannot move from {from:?} to {to:?}: only the next stage or a rewind to \
         'diagnose' or 'developer' is allowed"
    ))
}

fn target_of(record: &Object) -> Option<&str> {
    record
        .get("bugfix")
        .and_then(Value::as_object)
        .and_then(|bugfix| bugfix.get("target"))
        .and_then(Value::as_str)
}

/// The shape of a batch: an ordinary batch names none of the bugfix fields, a bugfix batch names
/// all three with their closed vocabularies.
///
/// # Errors
/// The first field that breaks the shape.
pub fn check_shape(batch: &Object) -> Check {
    let present = BUGFIX_RECORD_FIELDS
        .iter()
        .filter(|key| batch.contains_key(**key))
        .count();
    if present == 0 {
        return Ok(());
    }
    if present != BUGFIX_RECORD_FIELDS.len() {
        return fail("batch kind, bugfix and bugfix_stage are present together or not at all");
    }
    if !batch
        .get("kind")
        .and_then(Value::as_str)
        .is_some_and(|kind| BATCH_KINDS.contains(&kind))
    {
        return fail("batch kind is not a known batch kind");
    }
    let Some(bugfix) = batch.get("bugfix").and_then(Value::as_object) else {
        return fail("batch bugfix is not an object");
    };
    if bugfix.len() != BUGFIX_FIELDS.len()
        || !BUGFIX_FIELDS.iter().all(|key| bugfix.contains_key(*key))
    {
        return fail("batch bugfix must hold exactly qa_scope and target");
    }
    if !bugfix
        .get("qa_scope")
        .and_then(Value::as_str)
        .is_some_and(|scope| BUGFIX_QA_SCOPES.contains(&scope))
    {
        return fail("batch bugfix qa_scope is not a known QA scope");
    }
    let Some(target) = target_of(batch).filter(|target| valid_target(target)) else {
        return fail("batch bugfix target must be an integration/<name> or release/<name> branch");
    };
    if !batch
        .get("bugfix_stage")
        .and_then(Value::as_str)
        .is_some_and(|stage| stages(target).contains(&stage))
    {
        return fail("batch bugfix_stage is not a stage of its target");
    }
    Ok(())
}

/// A new batch: a well-formed shape, and a bugfix batch starts at `diagnose`.
///
/// # Errors
/// See [`check_shape`]; a bugfix batch at another stage.
pub fn check_new(batch: &Object) -> Check {
    check_shape(batch)?;
    match batch.get("bugfix_stage") {
        Some(stage) if stage.as_str() != Some(BUGFIX_STAGES[0]) => {
            fail("a new bugfix batch starts at the stage 'diagnose'")
        }
        _ => Ok(()),
    }
}

fn non_empty_text(value: Option<&Value>) -> bool {
    value
        .and_then(Value::as_str)
        .is_some_and(|text| !text.trim().is_empty())
}

/// A replaced batch: `kind` and `bugfix` never change, and a change of `bugfix_stage` is one move
/// of the stage machine that `decision.bugfix_stage` names; an unchanged stage carries no such
/// key.
///
/// # Errors
/// The first rule the replacement breaks.
pub fn check_replace(before: &Object, after: &Object, decision: Option<&Value>) -> Check {
    if before.get("kind") != after.get("kind") || before.get("bugfix") != after.get("bugfix") {
        return fail("batch kind and bugfix are immutable");
    }
    check_shape(after)?;
    let stage_decision = decision
        .and_then(Value::as_object)
        .and_then(|decision| decision.get("bugfix_stage"));
    let from = before.get("bugfix_stage");
    let to = after.get("bugfix_stage");
    if from == to {
        if stage_decision.is_some() {
            return fail("decision bugfix_stage names a move the batch did not make");
        }
        return Ok(());
    }
    if before
        .get("state")
        .and_then(Value::as_str)
        .is_some_and(|state| CLOSED_BATCH_STATES.contains(&state))
    {
        return fail("a closed batch never moves its bugfix_stage");
    }
    let (Some(from), Some(to), Some(target)) = (
        from.and_then(Value::as_str),
        to.and_then(Value::as_str),
        target_of(after),
    ) else {
        return fail("batch bugfix_stage is not a stage of its target");
    };
    let moved = stage_move(from, to, target)?;
    let Some(entry) = stage_decision.and_then(Value::as_object) else {
        return fail("a move of bugfix_stage needs its decision bugfix_stage");
    };
    let fields: &[&str] = if moved == "advance" {
        &BUGFIX_ADVANCE_FIELDS
    } else {
        &BUGFIX_REWIND_FIELDS
    };
    let well_formed = entry.len() == fields.len()
        && fields.iter().all(|key| entry.contains_key(*key))
        && entry.get("from_stage").and_then(Value::as_str) == Some(from)
        && entry.get("to_stage").and_then(Value::as_str) == Some(to)
        && entry.get("move").and_then(Value::as_str) == Some(moved)
        && (moved == "advance"
            || ["approved_at", "approved_by", "reason"]
                .iter()
                .all(|key| non_empty_text(entry.get(*key))));
    if !well_formed {
        return fail(format!(
            "decision bugfix_stage does not record the {moved} from {from:?} to {to:?}"
        ));
    }
    Ok(())
}

/// A batch and its immutable plan name the same `kind` and `bugfix`, or neither names them.
///
/// # Errors
/// A field present in one record only, or with another value.
pub fn check_plan(batch: &Object, plan: &Object) -> Check {
    for key in ["kind", "bugfix"] {
        if batch.contains_key(key) != plan.contains_key(key) {
            return fail("batch record is incomplete");
        }
        if batch.get(key) != plan.get(key) {
            return fail("batch record does not match its immutable plan");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_bug_stops_at_publish_and_a_hotfix_passes_the_release_gate() {
        assert_eq!(stages("integration/x").last(), Some(&"publish"));
        assert_eq!(stages("release/1.2").last(), Some(&"release-gate"));
        assert!(stage_move("publish", "release-gate", "integration/x").is_err());
        assert_eq!(
            stage_move("publish", "release-gate", "release/1.2"),
            Ok("advance")
        );
    }

    #[test]
    fn only_the_next_stage_or_a_rewind_to_diagnose_or_developer_is_allowed() {
        for target in ["integration/x", "release/1.2"] {
            let order = stages(target);
            for (from_index, from) in order.iter().enumerate() {
                for (to_index, to) in order.iter().enumerate() {
                    let expected = if to_index == from_index + 1 {
                        Some("advance")
                    } else if to_index < from_index && BUGFIX_REWIND_STAGES.contains(to) {
                        Some("rewind")
                    } else {
                        None
                    };
                    assert_eq!(
                        stage_move(from, to, target).ok(),
                        expected,
                        "{from} -> {to} ({target})"
                    );
                }
            }
        }
    }

    fn object(value: Value) -> Object {
        value.as_object().cloned().unwrap_or_default()
    }

    #[test]
    fn a_plan_names_the_kind_and_bugfix_of_its_batch_or_neither() {
        let bugfix = serde_json::json!({"qa_scope": "full", "target": "integration/x"});
        let batch = object(serde_json::json!({"kind": "bugfix", "bugfix": bugfix}));
        assert_eq!(check_plan(&batch, &batch.clone()), Ok(()));
        assert_eq!(check_plan(&Object::new(), &Object::new()), Ok(()));
        assert!(check_plan(&batch, &Object::new()).is_err());
        let other = object(serde_json::json!({"kind": "bugfix",
            "bugfix": {"qa_scope": "ticket-impact", "target": "integration/x"}}));
        assert!(check_plan(&batch, &other).is_err());
    }

    #[test]
    fn a_target_needs_a_known_prefix_and_a_name() {
        assert!(valid_target("integration/x"));
        assert!(valid_target("release/1.2"));
        for target in ["integration/", "release/", "main", "feature/x", ""] {
            assert!(!valid_target(target), "{target}");
        }
    }
}
