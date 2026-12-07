//! The skill profile an approved brief pins (issue #1316, ADR 0044): the snapshot
//! `skill_profile` `{name, skills: [{name, sha256}]}` and its digest `skill_profile_sha256`, as
//! Python `skill_profiles.skill_profile_sha256` computes it. No I/O: the input is a value of the
//! stored brief, never `.harness/skill-profiles.json` or its resolved file.
//!
//! The runtime does not validate profile or skill names or digests; that stays in Python. It only
//! refuses a shape Python could never have written.
//!
//! `verify` runs in the launch admission after `hook_policy::verify`, which has already proved
//! that the approval binds the transition the brief holds. This check therefore proves only that
//! the transition binds the pinned digest and that the snapshot hashes to it.

use serde_json::{Map, Value, json};
use state::canonical::compact_sha256;

use crate::hook_policy::{approval_mismatch, is_sha256};
use contracts::ErrorBody;

const MISMATCH_REMEDY: &str = "restore the approved brief and its approval binding, or approve a new dispatch with the current skill profile; nothing was written";

/// The digest of a `skill_profile` snapshot: the compact canonical JSON of
/// `{"profile": name, "skills": [{name, sha256}]}` with the skills sorted by name.
///
/// # Errors
/// What makes the shape one Python could not have written.
pub fn sha256(snapshot: &Value) -> Result<String, String> {
    let snapshot = snapshot
        .as_object()
        .ok_or("skill_profile is not an object")?;
    exact_fields(snapshot, &["name", "skills"], "skill_profile")?;
    let name = snapshot
        .get("name")
        .and_then(Value::as_str)
        .ok_or("skill_profile.name is not a string")?;
    let skills = snapshot
        .get("skills")
        .and_then(Value::as_array)
        .ok_or("skill_profile.skills is not a list")?;
    let mut entries = skills
        .iter()
        .map(entry)
        .collect::<Result<Vec<(&str, &str)>, String>>()?;
    // The byte order of UTF-8 equals the code point order Python sorts by.
    entries.sort_unstable();
    let entries: Vec<Value> = entries
        .into_iter()
        .map(|(name, sha256)| json!({"name": name, "sha256": sha256}))
        .collect();
    Ok(compact_sha256(&json!({"profile": name, "skills": entries})))
}

fn entry(item: &Value) -> Result<(&str, &str), String> {
    let item = item
        .as_object()
        .ok_or("a skill_profile skill is not an object")?;
    exact_fields(item, &["name", "sha256"], "a skill_profile skill")?;
    match (
        item.get("name").and_then(Value::as_str),
        item.get("sha256").and_then(Value::as_str),
    ) {
        (Some(name), Some(sha256)) => Ok((name, sha256)),
        _ => Err("a skill_profile skill has a name or sha256 that is not a string".to_owned()),
    }
}

fn exact_fields(record: &Map<String, Value>, fields: &[&str], what: &str) -> Result<(), String> {
    if let Some(key) = record.keys().find(|key| !fields.contains(&key.as_str())) {
        return Err(format!("{what} has the unknown field {key:?}"));
    }
    match fields.iter().find(|field| !record.contains_key(**field)) {
        Some(field) => Err(format!("{what} has no field {field:?}")),
        None => Ok(()),
    }
}

/// Check the skill profile the approved `brief` pins against the facts of that brief alone. A
/// brief with neither `skill_profile` nor `skill_profile_sha256` pins no profile and passes.
///
/// # Errors
/// `approval_mismatch` (domain policy, not retryable) naming the `binding` that does not hold,
/// with its `pinned` and `computed` values.
pub fn verify(brief: &Map<String, Value>) -> Result<(), ErrorBody> {
    let snapshot = brief.get("skill_profile");
    let pinned = brief.get("skill_profile_sha256");
    if snapshot.is_none() && pinned.is_none() {
        return Ok(());
    }
    let pinned = match pinned.and_then(Value::as_str) {
        Some(pinned) if is_sha256(pinned) => pinned,
        _ => {
            return Err(mismatch(
                "the approved brief pins no skill_profile_sha256 of 64 lower-case hex digits",
                "skill_profile_sha256",
                pinned.cloned(),
                None,
            ));
        }
    };
    let Some(snapshot) = snapshot else {
        return Err(mismatch(
            "the approved brief pins a skill_profile_sha256 without its skill_profile",
            "skill_profile",
            Some(json!(pinned)),
            None,
        ));
    };
    let bound = brief
        .get("transition")
        .and_then(|transition| transition.get("skill_profile_sha256"));
    if bound.and_then(Value::as_str) != Some(pinned) {
        return Err(mismatch(
            "the transition of the brief does not bind its skill_profile_sha256",
            "transition.skill_profile_sha256",
            Some(json!(pinned)),
            bound.cloned(),
        ));
    }
    match sha256(snapshot) {
        Ok(computed) if computed == pinned => Ok(()),
        Ok(computed) => Err(mismatch(
            "the skill_profile of the brief does not hash to its skill_profile_sha256",
            "skill_profile",
            Some(json!(pinned)),
            Some(json!(computed)),
        )),
        Err(problem) => Err(mismatch(
            &format!("the skill_profile of the brief cannot be hashed: {problem}"),
            "skill_profile",
            Some(json!(pinned)),
            None,
        )),
    }
}

fn mismatch(
    message: &str,
    binding: &str,
    pinned: Option<Value>,
    computed: Option<Value>,
) -> ErrorBody {
    approval_mismatch(message, MISMATCH_REMEDY, binding, pinned, computed)
}
