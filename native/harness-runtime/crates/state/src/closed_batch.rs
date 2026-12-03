//! Invariant I2 of ADR 0048: a closed batch has no dispatch with a live `dispatch_status`.
//!
//! `write` refuses a request that moves a batch to a closed state while one of its dispatches keeps
//! a status of `OPEN_DISPATCH_STATUSES`. In the reverse direction (issue #1370), it refuses a
//! request that leaves a dispatch of a closed batch with such a status. `validate` reports a closed batch that already breaks
//! the invariant as a warning. Both read the same query.

use rusqlite::Connection;
use rusqlite::types::Value as Sql;

use crate::vocabulary::{CLOSED_BATCH_STATES, OPEN_DISPATCH_STATUSES};

/// Whether a batch in `state` is closed.
pub(crate) fn is_closed(state: Option<&str>) -> bool {
    state.is_some_and(|state| CLOSED_BATCH_STATES.contains(&state))
}

/// A dispatch whose live status holds its batch open.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct LiveDispatch {
    pub batch_id: String,
    pub batch_state: String,
    pub dispatch_id: String,
    pub status: String,
}

/// Which batches the query looks at.
pub(crate) enum Scope<'a> {
    /// One batch, whatever its state.
    Batch(&'a str),
    /// Every batch in a closed state.
    Closed,
    /// One dispatch, when its batch is in a closed state.
    ClosedDispatch(&'a str),
}

fn placeholders(from: usize, count: usize) -> String {
    (from..from + count)
        .map(|index| format!("?{index}"))
        .collect::<Vec<_>>()
        .join(", ")
}

/// The filter on a closed batch state, with its parameters appended to `params`.
fn closed_filter(params: &mut Vec<Sql>) -> String {
    let from = params.len() + 1;
    params.extend(
        CLOSED_BATCH_STATES
            .iter()
            .map(|state| Sql::Text((*state).to_owned())),
    );
    format!(
        "b.state IN ({})",
        placeholders(from, CLOSED_BATCH_STATES.len())
    )
}

/// The dispatches with a live status in the batches of `scope`, ordered by batch and dispatch.
pub(crate) fn live_dispatches(
    connection: &Connection,
    scope: &Scope<'_>,
) -> rusqlite::Result<Vec<LiveDispatch>> {
    let mut params: Vec<Sql> = OPEN_DISPATCH_STATUSES
        .iter()
        .map(|state| Sql::Text((*state).to_owned()))
        .collect();
    let filter = match scope {
        Scope::Batch(id) => {
            params.push(Sql::Text((*id).to_owned()));
            format!("b.id = ?{}", params.len())
        }
        Scope::Closed => closed_filter(&mut params),
        Scope::ClosedDispatch(id) => {
            let closed = closed_filter(&mut params);
            params.push(Sql::Text((*id).to_owned()));
            format!("{closed} AND d.id = ?{}", params.len())
        }
    };
    let sql = format!(
        "SELECT b.id, b.state, d.id, ds.state FROM batch b
         JOIN dispatch d ON d.batch_id = b.id
         JOIN dispatch_status ds ON ds.id = d.id
         WHERE ds.state IN ({}) AND {filter}
         ORDER BY b.id, d.id",
        placeholders(1, OPEN_DISPATCH_STATUSES.len())
    );
    let mut statement = connection.prepare(&sql)?;
    statement
        .query_map(rusqlite::params_from_iter(params), |row| {
            Ok(LiveDispatch {
                batch_id: row.get(0)?,
                batch_state: row.get(1)?,
                dispatch_id: row.get(2)?,
                status: row.get(3)?,
            })
        })?
        .collect()
}
