//! One connection's conversation: `hello`, then requests (ADR 0021, section 3).
//!
//! A session turns one request frame into one response and says whether the connection must
//! close afterwards. It does no socket I/O: it only reads the state directory that `hello` and
//! `state.read` answer from, so every rule is tested against a scratch state without a socket.

use std::path::{Path, PathBuf};
use std::sync::Arc;

use contracts::{
    ErrorBody, ErrorCode, FailureDomain, HelloPayload, HelloResult, PROTOCOL_REMEDY,
    PROTOCOL_VERSION, ProtocolVersion, Request, Response, decode, negotiate,
};
use serde_json::{Value, json};

use crate::paths::{canonical, git_common_dir, repo_id};
use crate::token::SecretToken;

/// What every session of one server shares.
#[derive(Clone, Debug)]
pub struct Shared {
    pub token: SecretToken,
    pub repo_id: String,
    pub server_version: String,
    /// The state directory whose runtime store this runtime serves once the store is the
    /// authority (ADR 0020, section 1); `None` for a runtime that serves no state.
    pub state_dir: Option<PathBuf>,
    /// The read snapshots that span the requests of one command (ADR 0020, section 3).
    pub snapshots: Arc<state::read_session::Registry>,
    /// The process supervisor of the executions (ADR 0022).
    pub supervisor: Arc<supervisor::Supervisor>,
    /// The owners of a runtime the autostart hook started (ADR 0031); a manual runtime never
    /// stops by itself.
    pub lifetime: Arc<crate::lifetime::Lifetime>,
    /// Live `auto_pilot` controller and read-only `saga_steps` inspection seam (ADR 0054).
    pub autopilot: Arc<crate::autopilot::AutopilotController>,
}

/// One `hello` feature of this runtime besides the supervisor's (`supervisor::FEATURES`).
#[derive(Clone, Copy, Debug)]
struct Feature {
    name: &'static str,
    /// Listed only while the state directory has a runtime store that is the authority.
    needs_store: bool,
    /// An operation that `Session::handle` dispatches; `false` names a capability of another
    /// operation, which no request names.
    operation: bool,
}

impl Feature {
    /// An operation every runtime answers, a manual one and one that serves no state too.
    const fn always(name: &'static str) -> Self {
        Self {
            name,
            needs_store: false,
            operation: true,
        }
    }

    /// An operation of the runtime store.
    const fn of_store(name: &'static str) -> Self {
        Self {
            name,
            needs_store: true,
            operation: true,
        }
    }

    /// A capability of the store that another operation carries.
    const fn store_capability(name: &'static str) -> Self {
        Self {
            name,
            needs_store: true,
            operation: false,
        }
    }
}

/// The features `hello` lists, in this order, before the supervisor's. `Session::handle` serves
/// the operations of this table and of `supervisor::FEATURES` only; a unit test checks that it
/// routes each of them.
const FEATURES: [Feature; 20] = [
    // The owners of the runtime (ADR 0031): every runtime answers them, a manual one too.
    Feature::always("status"),
    Feature::always("shutdown"),
    Feature::always("runtime.attach"),
    Feature::always("runtime.release"),
    Feature::of_store("state.read"),
    Feature::of_store("state.write"),
    Feature::of_store("state.validate"),
    Feature::of_store("qa.lane.inspect"),
    // The recovery records of a batch (ADR 0026): its operational hold and its intent.
    Feature::store_capability("state.recovery"),
    // The bugfix batch of ADR 0052: the store of this runtime has the schema version 9, whose
    // batch carries `kind` and `bugfix_stage`, so Python may create a bugfix batch.
    Feature::store_capability("state.bugfix"),
    // The verdict on the stored QA evidence of a Release Gate pair (ADR 0021, section 7).
    Feature::of_store("qa.evidence.verify"),
    // The managed issue worktrees that a sandboxed coordinator cannot create or remove itself
    // (issue #1180).
    Feature::of_store("worktree.create"),
    Feature::of_store("worktree.remove"),
    // A commit, a rebase and a merge in a managed worktree whose git metadata the sandbox mounts
    // read-only (#1246).
    Feature::of_store("worktree.commit"),
    Feature::of_store("worktree.rebase"),
    Feature::of_store("worktree.merge"),
    // Live auto_pilot controller and read-only Saga inspection (ADR 0054).
    Feature::of_store("autopilot.start"),
    Feature::of_store("autopilot.status"),
    Feature::of_store("autopilot.stop"),
    Feature::of_store("saga.status"),
];

/// The answer to one frame.
#[derive(Debug)]
pub struct Reply {
    pub response: Response,
    /// The connection is closed after the response is written.
    pub close: bool,
}

/// The state of one connection: the protocol version `hello` negotiated, once it did, and the
/// pid of the client as the kernel reported it.
#[derive(Debug, Default)]
pub struct Session {
    negotiated: Option<ProtocolVersion>,
    peer_pid: Option<u32>,
    stop_requested: bool,
}

fn operation_id_of(body: &[u8]) -> String {
    decode::<Value>(body)
        .ok()
        .and_then(|value| value.get("operation_id")?.as_str().map(str::to_owned))
        .unwrap_or_default()
}

fn extract_enrich_ids(request: &Request) -> (Option<&str>, Option<&str>, Option<&str>) {
    let payload = request.payload.as_ref().and_then(Value::as_object);
    let field = |name: &str| {
        payload
            .and_then(|map| map.get(name))
            .and_then(Value::as_str)
    };
    (
        request
            .dispatch_id
            .as_deref()
            .or_else(|| field("dispatch_id")),
        request.batch_id.as_deref().or_else(|| field("batch_id")),
        field("ticket"),
    )
}

fn failure(operation_id: &str, error: ErrorBody, close: bool) -> Reply {
    failure_with_target("harness.runtime.ipc.session", operation_id, error, close)
}

fn failure_with_target(target: &str, operation_id: &str, error: ErrorBody, close: bool) -> Reply {
    macro_rules! emit_failure {
        ($level:ident, $target:literal, $event:literal, $message:literal) => {
            tracing::$level!(
                target: $target,
                event = $event,
                correlation_id = %operation_id,
                code = error.code.as_str(),
                detail = %error.message,
                $message
            )
        };
    }
    let is_error = matches!(
        error.code,
        ErrorCode::Internal | ErrorCode::InvariantViolation
    );
    let is_worktree = target == "harness.runtime.ipc.worktree";
    match (is_error, is_worktree) {
        (true, true) => emit_failure!(
            error,
            "harness.runtime.ipc.worktree",
            "ipc.worktree_error",
            "IPC worktree operation failed"
        ),
        (true, false) => emit_failure!(
            error,
            "harness.runtime.ipc.session",
            "ipc.request_error",
            "IPC request failed"
        ),
        (false, true) => emit_failure!(
            warn,
            "harness.runtime.ipc.worktree",
            "ipc.worktree_refused",
            "IPC worktree operation refused"
        ),
        (false, false) => emit_failure!(
            warn,
            "harness.runtime.ipc.session",
            "ipc.request_refused",
            "IPC request refused"
        ),
    }
    Reply {
        response: Response::error(operation_id, error),
        close,
    }
}

impl Session {
    pub fn new() -> Self {
        Self::default()
    }

    /// A session of the client process `peer_pid` (`SO_PEERCRED`, `GetNamedPipeClientProcessId`).
    pub fn for_peer(peer_pid: Option<u32>) -> Self {
        Self {
            negotiated: None,
            peer_pid,
            stop_requested: false,
        }
    }

    /// Whether this connection asked the runtime to stop (`shutdown`). The server sets its stop
    /// flag only after the reply is written, so the client always reads the answer.
    pub fn stop_requested(&self) -> bool {
        self.stop_requested
    }

    /// The reply to one frame body, given the current time in UTC milliseconds.
    pub fn handle(&mut self, shared: &Shared, body: &[u8], now_ms: u64) -> Reply {
        let request: Request = match decode(body) {
            Ok(request) => request,
            Err(err) => return malformed(&operation_id_of(body), &err.to_string()),
        };
        let (dispatch_id, batch_id, ticket) = extract_enrich_ids(&request);
        let _span = tracing::info_span!(
            target: "harness.runtime.ipc.session",
            "ipc_request",
            correlation_id = %request.operation_id,
            operation = %request.operation,
            dispatch_id = dispatch_id,
            batch_id = batch_id,
            ticket = ticket,
        )
        .entered();
        tracing::debug!(
            target: "harness.runtime.ipc.session",
            event = "ipc.request_received",
            operation = %request.operation,
            "handling IPC request"
        );
        if request.request_deadline < now_ms {
            return failure(
                &request.operation_id,
                ErrorBody::new(
                    ErrorCode::DeadlineExceeded,
                    FailureDomain::Timeout,
                    false,
                    "the request deadline had passed when the runtime read the request",
                    "send the request again with a later request_deadline",
                )
                .with_fact("now_ms", now_ms),
                false,
            );
        }
        if request.operation == "hello" {
            return self.hello(shared, &request);
        }
        let Some(negotiated) = self.negotiated else {
            return failure(
                &request.operation_id,
                ErrorBody::new(
                    ErrorCode::UnauthorizedPeer,
                    FailureDomain::Policy,
                    false,
                    "the connection has not completed hello",
                    "send hello with the runtime token before any other request",
                ),
                true,
            );
        };
        if request.protocol_version.major != negotiated.major {
            return failure(
                &request.operation_id,
                ErrorBody::new(
                    ErrorCode::ProtocolUnsupported,
                    FailureDomain::Tooling,
                    false,
                    "the request names another protocol major than hello negotiated",
                    "send the negotiated protocol_version",
                )
                .with_fact("negotiated_major", negotiated.major),
                false,
            );
        }
        #[cfg(debug_assertions)]
        state::hooks::trace(&format!("request:{}", request.operation));
        // The feature table decides what is served; the match only routes it.
        if !dispatched(shared, &request.operation) {
            return unknown_operation(&request);
        }
        match request.operation.as_str() {
            "status" => ok(
                &request.operation_id,
                json!({
                    "state": "serving",
                    "pid": std::process::id(),
                    "repo_id": shared.repo_id,
                    // The PATH the workers this runtime spawns resolve their binaries on.
                    "search_path": std::env::var_os("PATH")
                        .map(|v| v.to_string_lossy().into_owned()),
                }),
            ),
            // The same stop as SIGTERM (`harness-runtime stop`): the connection closes after the
            // answer, and the executions outlive the runtime.
            "shutdown" => {
                self.stop_requested = true;
                Reply {
                    response: Response::ok(
                        &request.operation_id,
                        json!({"state": "stopping", "pid": std::process::id()}),
                    ),
                    close: true,
                }
            }
            "runtime.attach" => runtime_attach(shared, &request),
            "runtime.release" => runtime_release(shared, &request),
            "state.read" => state_read(shared, &request, negotiated.minor),
            "state.write" => state_write(shared, &request, self.peer_pid),
            "qa.lane.inspect" => qa_lane_inspect(shared, &request),
            "qa.evidence.verify" => qa_evidence_verify(shared, &request),
            "state.validate" => state_validate(shared, &request),
            "worktree.create" => worktree_operation(
                shared,
                &request,
                negotiated.minor,
                WORKTREE_SINCE_MINOR,
                crate::worktree::create,
            ),
            "worktree.remove" => worktree_operation(
                shared,
                &request,
                negotiated.minor,
                WORKTREE_SINCE_MINOR,
                crate::worktree::remove,
            ),
            "worktree.commit" => worktree_operation(
                shared,
                &request,
                negotiated.minor,
                WORKTREE_CHANGE_SINCE_MINOR,
                crate::worktree::commit,
            ),
            "worktree.rebase" => worktree_operation(
                shared,
                &request,
                negotiated.minor,
                WORKTREE_CHANGE_SINCE_MINOR,
                crate::worktree::rebase,
            ),
            "worktree.merge" => worktree_operation(
                shared,
                &request,
                negotiated.minor,
                WORKTREE_CHANGE_SINCE_MINOR,
                crate::worktree::merge,
            ),
            "execution.launch" => answer(&request, shared.supervisor.launch(&request)),
            "execution.observe" => answer(&request, shared.supervisor.observe(&request)),
            "container.observe" => answer(&request, shared.supervisor.container_observe(&request)),
            "container.objects" => answer(&request, shared.supervisor.container_objects(&request)),
            "container.remove" => answer(&request, shared.supervisor.container_remove(&request)),
            "qa.run" => answer(&request, shared.supervisor.qa_run(&request)),
            "qa.stop" => answer(&request, shared.supervisor.qa_stop(&request)),
            "autopilot.start" => autopilot_operation(shared, &request, negotiated.minor, |ctrl| {
                ctrl.start_epic(request.payload.as_ref(), &request.operation_id)
            }),
            "autopilot.status" => {
                autopilot_operation(shared, &request, negotiated.minor, |ctrl| ctrl.status())
            }
            "autopilot.stop" => {
                autopilot_operation(shared, &request, negotiated.minor, |ctrl| ctrl.stop())
            }
            "saga.status" => autopilot_operation(shared, &request, negotiated.minor, |ctrl| {
                ctrl.saga_status(request.payload.as_ref())
            }),
            // An operation of the table without a route: a unit test keeps this arm unreachable.
            _ => unknown_operation(&request),
        }
    }

    fn hello(&mut self, shared: &Shared, request: &Request) -> Reply {
        let id = &request.operation_id;
        let Some(payload) = request.payload.clone() else {
            return malformed(id, "hello needs a payload");
        };
        let hello: HelloPayload = match serde_json::from_value(payload) {
            Ok(hello) => hello,
            Err(err) => return malformed(id, &err.to_string()),
        };
        if !shared.token.matches(&hello.token) {
            return failure(
                id,
                ErrorBody::new(
                    ErrorCode::UnauthorizedPeer,
                    FailureDomain::Policy,
                    false,
                    "the token is not the runtime's token",
                    "read the token file of this runtime again; a restarted runtime writes a new one",
                ),
                true,
            );
        }
        if !serves_repository(shared, &hello.repo_root) {
            return failure(
                id,
                ErrorBody::new(
                    ErrorCode::PolicyDenied,
                    FailureDomain::Policy,
                    false,
                    "this runtime serves another repository",
                    "connect to the runtime socket of the repository you work in",
                ),
                true,
            );
        }
        let Some(version) = negotiate(PROTOCOL_VERSION, hello.protocol) else {
            return failure(
                id,
                ErrorBody::new(
                    ErrorCode::ProtocolUnsupported,
                    FailureDomain::Tooling,
                    false,
                    "the client and the runtime share no protocol major version",
                    "update harness or harness-runtime so that both speak the same protocol major",
                )
                .with_fact("server", json!(PROTOCOL_VERSION))
                .with_fact("client", json!(hello.protocol)),
                true,
            );
        };
        self.negotiated = Some(version);
        // The store is the authority only after a cutover, which can happen while this runtime
        // lives, so every `hello` asks again.
        let store_id = shared.state_dir.as_deref().and_then(state::read::store_id);
        let mut features: Vec<String> = FEATURES
            .iter()
            .filter(|feature| store_id.is_some() || !feature.needs_store)
            .map(|feature| feature.name.to_owned())
            .collect();
        if store_id.is_some() && supervisor::Supervisor::supported() {
            features.extend(supervisor::FEATURES.map(str::to_owned));
        }
        let result = HelloResult {
            protocol: version,
            server_version: shared.server_version.clone(),
            store_id,
            features,
        };
        ok(id, json!(result))
    }
}

/// Whether this runtime serves the supervisor operation `operation` for its store: a platform
/// whose supervisor lists it in the `hello` features, and a state directory. Windows serves
/// `execution.*` only, so `container.*` and `qa.*` stay unknown operations there.
fn supervised(shared: &Shared, operation: &str) -> bool {
    supervisor::Supervisor::supported()
        && shared.state_dir.is_some()
        && supervisor::FEATURES.contains(&operation)
}

/// Whether `Session::handle` serves `operation` here: an operation of the feature table, or a
/// supervisor operation this runtime supervises.
fn dispatched(shared: &Shared, operation: &str) -> bool {
    FEATURES
        .iter()
        .any(|feature| feature.operation && feature.name == operation)
        || supervised(shared, operation)
}

fn unknown_operation(request: &Request) -> Reply {
    failure(
        &request.operation_id,
        ErrorBody::new(
            ErrorCode::UnknownOperation,
            FailureDomain::Tooling,
            false,
            format!(
                "the runtime does not serve the operation {:?}",
                request.operation
            ),
            "use an operation the hello features list names, or update the runtime",
        ),
        false,
    )
}

/// The owner key of a `runtime.attach` or `runtime.release` payload, and the payload.
fn owner_key<'a>(request: &'a Request, allowed: &[&str]) -> Result<(&'a str, &'a Value), String> {
    let Some(payload) = request
        .payload
        .as_ref()
        .filter(|payload| payload.is_object())
    else {
        return Err(format!("{} needs a payload object", request.operation));
    };
    if let Some(field) = payload.as_object().and_then(|fields| {
        fields
            .keys()
            .find(|field| !allowed.contains(&field.as_str()))
    }) {
        return Err(format!("unknown payload field {field:?}"));
    }
    match payload.get("key").and_then(Value::as_str) {
        Some(key) if crate::lifetime::valid_key(key) => Ok((key, payload)),
        _ => Err(format!(
            "key must be 1 to {} characters of [A-Za-z0-9._:/-]",
            crate::lifetime::MAX_KEY_LEN
        )),
    }
}

/// What still needs the store of this runtime (ADR 0031, section 3).
fn busy(shared: &Shared) -> Vec<String> {
    shared
        .state_dir
        .as_deref()
        .map(state::idle::busy)
        .unwrap_or_default()
}

/// `runtime.attach`: add or renew the owner `key`; `owner_pid` names the process whose death
/// releases it (ADR 0031, section 2).
fn runtime_attach(shared: &Shared, request: &Request) -> Reply {
    let id = &request.operation_id;
    let (key, payload) = match owner_key(request, &["key", "owner_pid"]) {
        Ok(found) => found,
        Err(detail) => return malformed(id, &detail),
    };
    let owner_pid = match payload.get("owner_pid") {
        None | Some(Value::Null) => None,
        Some(pid) => match pid.as_i64().filter(|pid| *pid > 0) {
            Some(pid) => Some(pid),
            None => return malformed(id, "owner_pid must be a positive integer"),
        },
    };
    let identity =
        owner_pid.and_then(|pid| state::identity::observe(pid, &state::identity::observer()));
    let attached = shared
        .lifetime
        .attach(key, identity, std::time::Instant::now());
    let mut result = shared.lifetime.describe(&busy(shared));
    result["attached"] = json!(attached);
    ok(id, result)
}

/// `runtime.release`: remove the owner `key`. It never stops the runtime by itself: the accept
/// loop decides that (ADR 0031, section 2).
fn runtime_release(shared: &Shared, request: &Request) -> Reply {
    let id = &request.operation_id;
    let key = match owner_key(request, &["key"]) {
        Ok((key, _)) => key,
        Err(detail) => return malformed(id, &detail),
    };
    let released = shared.lifetime.release(key);
    let mut result = shared.lifetime.describe(&busy(shared));
    result["released"] = json!(released);
    ok(id, result)
}

/// The reply of an execution operation (ADR 0022).
fn answer(request: &Request, outcome: Result<Value, ErrorBody>) -> Reply {
    match outcome {
        Ok(result) => ok(&request.operation_id, result),
        Err(error) => failure(&request.operation_id, error, false),
    }
}

/// The protocol minor a filtered read needs: version 7 added the `filter` payload field of
/// `state.read` (ADR 0020, section 3). A peer that negotiated an older minor gets a typed
/// `protocol_unsupported` instead of a `malformed_request` for a field it never learned. It is
/// the minor that introduced the field, not `PROTOCOL_VERSION.minor`: a later minor keeps it.
const FILTER_SINCE_MINOR: u32 = 7;
const _: () = assert!(FILTER_SINCE_MINOR <= PROTOCOL_VERSION.minor);

/// The protocol minor a paged read needs: version 10 added the `page` payload field of
/// `state.read` and the `next` field of its answer (ADR 0049). A peer that negotiated an older
/// minor gets a typed `protocol_unsupported`, and the client reads the collection whole instead.
const PAGE_SINCE_MINOR: u32 = 10;
const _: () = assert!(PAGE_SINCE_MINOR <= PROTOCOL_VERSION.minor);

/// The `protocol_unsupported` refusal of a `state.read` payload field that needs the protocol
/// minor `required`.
fn newer_read_field(id: &str, field: &str, negotiated_minor: u32, required: u32) -> Reply {
    newer_minor(
        id,
        &format!("the {field} of state.read"),
        "read again",
        negotiated_minor,
        required,
    )
}

/// The `protocol_unsupported` refusal of `subject`, which needs the protocol minor `required`; the
/// remedy ends with `retry`.
fn newer_minor(
    id: &str,
    subject: &str,
    retry: &str,
    negotiated_minor: u32,
    required: u32,
) -> Reply {
    failure(
        id,
        ErrorBody::new(
            ErrorCode::ProtocolUnsupported,
            FailureDomain::Tooling,
            false,
            format!("{subject} needs a newer protocol minor"),
            format!(
                "update harness or harness-runtime so that both speak protocol 1.{required}, then {retry}"
            ),
        )
        .with_fact("negotiated_minor", negotiated_minor)
        .with_fact("required_minor", required),
        false,
    )
}

/// `state.read`: records of the runtime store in the form of the legacy ledger files.
fn state_read(shared: &Shared, request: &Request, negotiated_minor: u32) -> Reply {
    let id = &request.operation_id;
    let names = |field: &str| {
        request
            .payload
            .as_ref()
            .and_then(|payload| payload.get(field))
            .is_some_and(|value| !value.is_null())
    };
    if names("filter") && negotiated_minor < FILTER_SINCE_MINOR {
        return newer_read_field(id, "filter", negotiated_minor, FILTER_SINCE_MINOR);
    }
    if names("page") && negotiated_minor < PAGE_SINCE_MINOR {
        return newer_read_field(id, "page", negotiated_minor, PAGE_SINCE_MINOR);
    }
    let Some(state_dir) = shared.state_dir.as_deref() else {
        return no_state(id);
    };
    match shared.snapshots.read(
        state_dir,
        request.payload.as_ref(),
        request.expected_revision,
    ) {
        Ok(answer) => {
            let mut result = json!({
                "records": answer.records,
                "revisions": answer.revisions,
                "generation_revision": answer.generation_revision,
            });
            if let Some(snapshot) = answer.snapshot {
                result["snapshot"] = json!(snapshot);
            }
            if answer.paged {
                result["next"] = json!(answer.next);
            }
            let mut response = Response::ok(id, result);
            response.revision = Some(answer.revision);
            Reply {
                response,
                close: false,
            }
        }
        Err(error) => read_refusal(id, error),
    }
}

/// The reply to a refused read of the store.
fn read_refusal(id: &str, error: state::read::ReadError) -> Reply {
    use state::read::ReadError;

    let refusal = |code, domain, retryable, message: String, remedy: &str| {
        failure(
            id,
            ErrorBody::new(code, domain, retryable, message, remedy),
            false,
        )
    };
    match error {
        ReadError::NotAttached(reason) => refusal(
            ErrorCode::NotFound,
            FailureDomain::Policy,
            false,
            format!("the runtime store is not the authority of this repository: {reason}"),
            "run `harness-runtime migrate --repo <repo>`, or use the installation that matches the state",
        ),
        ReadError::Malformed(detail) => {
            let Reply { response, .. } = malformed(id, &detail);
            Reply {
                response,
                close: false,
            }
        }
        ReadError::RevisionConflict { expected, actual } => failure(
            id,
            ErrorBody::new(
                ErrorCode::RevisionConflict,
                FailureDomain::Infrastructure,
                true,
                "the store changed since the revision the request expected",
                "read again",
            )
            .with_fact("expected_revision", expected)
            .with_fact("actual_revision", actual),
            false,
        ),
        ReadError::Broken(broken) => failure(id, broken.to_error(), false),
        ReadError::TooLarge => failure(
            id,
            ErrorBody::new(
                ErrorCode::MalformedRequest,
                FailureDomain::Tooling,
                false,
                "the answer would not fit one frame",
                "ask for fewer collections or paths in one request",
            )
            .with_fact("reason", "answer_too_large"),
            false,
        ),
        ReadError::Store {
            message,
            busy: true,
        } => refusal(
            ErrorCode::StoreBusy,
            FailureDomain::Infrastructure,
            true,
            format!("the store is busy: {message}"),
            "repeat the command",
        ),
        ReadError::Snapshot { reason, detail } => failure(
            id,
            ErrorBody::new(
                ErrorCode::StoreBusy,
                FailureDomain::Infrastructure,
                true,
                format!("the read snapshot cannot answer: {detail}"),
                "read again from a new snapshot",
            )
            .with_fact("reason", reason),
            false,
        ),
        ReadError::Store {
            message,
            busy: false,
        } => refusal(
            ErrorCode::Internal,
            FailureDomain::Infrastructure,
            false,
            format!("the store cannot be read: {message}"),
            state::store_error::REPEAT_OR_RESTORE_REMEDY,
        ),
    }
}

/// `qa.lane.inspect`: the QA lease, its fencing token, whether its expiry passed and the verdict on
/// its owner (ADR 0020, section 7). It reads without a write lock.
fn qa_lane_inspect(shared: &Shared, request: &Request) -> Reply {
    let id = &request.operation_id;
    let Some(state_dir) = shared.state_dir.as_deref() else {
        return no_state(id);
    };
    match state::lease::inspect(state_dir) {
        Ok(answer) => ok(id, answer),
        Err(error) => read_refusal(id, error),
    }
}

/// `qa.evidence.verify` (`qa_evidence_verify` of ADR 0021, section 7): the verdict on the stored
/// QA evidence of one Release Gate pair. It reads one snapshot of the store and writes nothing, so
/// a repeat is safe; a refused pair is an `ok` answer whose verdict is `refused`.
fn qa_evidence_verify(shared: &Shared, request: &Request) -> Reply {
    let id = &request.operation_id;
    let Some(state_dir) = shared.state_dir.as_deref() else {
        return no_state(id);
    };
    match state::qa_evidence::verify(state_dir, request.payload.as_ref()) {
        Ok(answer) => ok(id, answer),
        Err(error) => read_refusal(id, error),
    }
}

/// `state.write`: the mutations of one command, applied in one transaction (ADR 0020, section 3).
fn state_write(shared: &Shared, request: &Request, peer_pid: Option<u32>) -> Reply {
    let id = &request.operation_id;
    let Some(state_dir) = shared.state_dir.as_deref() else {
        return no_state(id);
    };
    match state::write::write_for(state_dir, request, peer_pid) {
        Ok(written) => {
            let mut response = Response::ok(id, written.result);
            response.revision = Some(written.revision);
            Reply {
                response,
                close: false,
            }
        }
        Err(error) => failure(id, error, false),
    }
}

/// `state.validate`: the verification of the store; `{"full": true}` recomputes everything from
/// the genesis of the audit chain and does not use the checkpoint (ADR 0020, section 4).
fn state_validate(shared: &Shared, request: &Request) -> Reply {
    let id = &request.operation_id;
    let full = match request.payload.as_ref() {
        None => false,
        Some(Value::Object(members))
            if members.keys().all(|key| key == "full")
                && members.get("full").is_none_or(Value::is_boolean) =>
        {
            members.get("full") == Some(&Value::Bool(true))
        }
        Some(_) => return malformed(id, "the payload is {\"full\": <bool>} or none"),
    };
    let Some(state_dir) = shared.state_dir.as_deref() else {
        return no_state(id);
    };
    match state::validate::validate(state_dir, full) {
        Ok(result) => ok(id, result),
        Err(error) => failure(id, error, false),
    }
}

/// The protocol minor the worktree operations need: version 8 added `worktree.create` and
/// `worktree.remove` (issue #1180). A peer that negotiated an older minor gets a typed
/// `protocol_unsupported` for an operation its protocol does not define. It is the minor that
/// introduced the operations, not `PROTOCOL_VERSION.minor`: a later minor keeps it.
const WORKTREE_SINCE_MINOR: u32 = 8;
const _: () = assert!(WORKTREE_SINCE_MINOR <= PROTOCOL_VERSION.minor);
/// The protocol minor of `worktree.commit`, `worktree.rebase` and `worktree.merge`: version 9
/// added them (issue #1246).
const WORKTREE_CHANGE_SINCE_MINOR: u32 = 9;
const _: () = assert!(WORKTREE_CHANGE_SINCE_MINOR <= PROTOCOL_VERSION.minor);
/// The protocol minor of `autopilot.start`, `autopilot.status`, `autopilot.stop`, and
/// `saga.status`: version 11 added them (issue #1654).
const AUTOPILOT_SINCE_MINOR: u32 = 11;
const _: () = assert!(AUTOPILOT_SINCE_MINOR <= PROTOCOL_VERSION.minor);

fn autopilot_operation<F>(
    shared: &Shared,
    request: &Request,
    negotiated_minor: u32,
    serve: F,
) -> Reply
where
    F: FnOnce(&crate::autopilot::AutopilotController) -> Result<Value, ErrorBody>,
{
    if negotiated_minor < AUTOPILOT_SINCE_MINOR {
        return newer_minor(
            &request.operation_id,
            &format!("the operation {}", request.operation),
            "send the request again",
            negotiated_minor,
            AUTOPILOT_SINCE_MINOR,
        );
    }
    if shared.state_dir.is_none() {
        return no_state(&request.operation_id);
    }
    answer(request, serve(&shared.autopilot))
}

/// A `worktree.*` operation: a managed issue worktree that a sandboxed coordinator cannot create,
/// remove, commit, rebase or merge in itself, because its sandbox mounts `.git/worktrees`
/// read-only (issues #1180 and #1246). `since` is the protocol minor that added
/// the operation; `serve` is the operation of `crate::worktree`.
fn worktree_operation(
    shared: &Shared,
    request: &Request,
    negotiated_minor: u32,
    since: u32,
    serve: fn(Option<&Path>, Option<&Value>) -> Result<Value, ErrorBody>,
) -> Reply {
    let _span = tracing::info_span!(
        target: "harness.runtime.ipc.worktree",
        "ipc_worktree",
        operation = %request.operation,
        correlation_id = %request.operation_id,
    )
    .entered();
    if negotiated_minor < since {
        return newer_minor(
            &request.operation_id,
            &format!("the operation {}", request.operation),
            "send the request again",
            negotiated_minor,
            since,
        );
    }
    match serve(shared.state_dir.as_deref(), request.payload.as_ref()) {
        Ok(result) => ok(&request.operation_id, result),
        Err(error) => failure_with_target(
            "harness.runtime.ipc.worktree",
            &request.operation_id,
            error,
            false,
        ),
    }
}

/// A client names its repository by a working tree root. The runtime serves the repository, not
/// one checkout: a linked worktree has the repo-id of its main checkout (ADR 0021, section 2),
/// the id that picked this socket, so it is the same repository.
fn serves_repository(shared: &Shared, client_root: &str) -> bool {
    canonical(Path::new(client_root))
        .and_then(|root| git_common_dir(&root).map_err(std::io::Error::other))
        .is_ok_and(|common| repo_id(&common) == shared.repo_id)
}

/// The `ok` answer `result`; the connection stays open.
fn ok(id: &str, result: Value) -> Reply {
    Reply {
        response: Response::ok(id, result),
        close: false,
    }
}

/// The refusal of a store operation by a runtime that serves no state.
fn no_state(id: &str) -> Reply {
    failure(
        id,
        ErrorBody::new(
            ErrorCode::NotFound,
            FailureDomain::Policy,
            false,
            "this runtime serves no state",
            "start the runtime with `harness-runtime serve --repo <repo>` of the repository",
        ),
        false,
    )
}

fn malformed(operation_id: &str, detail: &str) -> Reply {
    failure(
        operation_id,
        ErrorBody::malformed(detail, PROTOCOL_REMEDY),
        false,
    )
}

#[cfg(test)]
mod tests {
    use std::fs;
    use std::path::PathBuf;

    use contracts::Status;

    use super::*;
    use crate::test_scratch::TempDir;

    const NOW: u64 = 1_000;

    /// A scratch directory with a `.git` directory: the root of a repository, removed with the
    /// returned guard.
    fn scratch_repository(name: &str) -> (TempDir, PathBuf) {
        let base = crate::test_scratch::scratch(&format!("hr-session-{name}"));
        fs::create_dir_all(base.join("repo/.git")).unwrap();
        let root = canonical(&base.join("repo")).unwrap();
        (base, root)
    }

    fn shared_for(root: &Path) -> Shared {
        let id = repo_id(&git_common_dir(root).unwrap());
        Shared {
            token: SecretToken::new("secret".to_owned()),
            repo_id: id,
            server_version: "9.9.9".to_owned(),
            state_dir: None,
            snapshots: Default::default(),
            supervisor: Default::default(),
            lifetime: Default::default(),
            autopilot: Default::default(),
        }
    }

    /// A server state, the root of the repository it serves, the root a client says in `hello`,
    /// and the guard that removes the repository.
    fn setup() -> (Shared, PathBuf, TempDir) {
        let (base, root) = scratch_repository("shared");
        (shared_for(&root), root, base)
    }

    fn hello_body(client_root: &Path, token: &str, min: u32, max: u32) -> Vec<u8> {
        serde_json::to_vec(&json!({
            "protocol_version": {"major": max, "minor": 0},
            "operation_id": "h",
            "operation": "hello",
            "request_deadline": NOW + 1,
            "payload": {
                "protocol": {"min": {"major": min, "minor": 0}, "max": {"major": max, "minor": 0}},
                "client_version": "1",
                "repo_root": client_root,
                "token": token,
            },
        }))
        .unwrap()
    }

    fn status_body(major: u32, operation: &str, deadline: u64) -> Vec<u8> {
        serde_json::to_vec(&json!({
            "protocol_version": {"major": major, "minor": 0},
            "operation_id": "s",
            "operation": operation,
            "request_deadline": deadline,
        }))
        .unwrap()
    }

    fn code(reply: &Reply) -> ErrorCode {
        assert_eq!(reply.response.status, Status::Error);
        reply.response.error.as_ref().unwrap().code
    }

    fn authenticated(shared: &Shared, root: &Path) -> Session {
        let mut session = Session::new();
        let reply = session.handle(shared, &hello_body(root, "secret", 1, 1), NOW);
        assert_eq!(reply.response.status, Status::Ok);
        session
    }

    #[test]
    fn hello_with_the_token_negotiates_the_version_and_names_the_server() {
        let (shared, root, _dir) = setup();

        let reply = Session::new().handle(&shared, &hello_body(&root, "secret", 1, 1), NOW);

        let result = reply.response.result.unwrap();
        assert_eq!(result["protocol"], json!({"major": 1, "minor": 0}));
        assert_eq!(result["server_version"], "9.9.9");
        assert_eq!(result["store_id"], Value::Null);
        assert!(!reply.close);
    }

    #[test]
    fn the_debug_form_of_shared_never_shows_the_token() {
        let (shared, _, _dir) = setup();

        let shown = format!("{shared:?}");

        assert!(!shown.contains("secret"), "{shown}");
        assert!(shown.contains("SecretToken(<redacted>)"), "{shown}");
    }

    #[test]
    fn a_wrong_token_is_unauthorized_and_closes_the_connection() {
        let (shared, root, _dir) = setup();

        let reply = Session::new().handle(&shared, &hello_body(&root, "guess", 1, 1), NOW);

        assert_eq!(code(&reply), ErrorCode::UnauthorizedPeer);
        assert!(reply.close);
    }

    #[test]
    fn an_incompatible_major_is_protocol_unsupported_with_both_versions() {
        let (shared, root, _dir) = setup();

        let reply = Session::new().handle(&shared, &hello_body(&root, "secret", 2, 2), NOW);

        assert_eq!(code(&reply), ErrorCode::ProtocolUnsupported);
        let error = reply.response.error.unwrap();
        assert_eq!(error.facts["server"], json!({"major": 1, "minor": 11}));
        assert!(error.remedy.contains("update harness"));
        assert!(reply.close);
    }

    #[test]
    fn hello_for_another_repository_is_refused() {
        let (shared, _, _dir) = setup();
        let (_other_dir, other) = scratch_repository("other");

        let reply = Session::new().handle(&shared, &hello_body(&other, "secret", 1, 1), NOW);

        assert_eq!(code(&reply), ErrorCode::PolicyDenied);
    }

    #[test]
    fn hello_from_a_path_that_is_no_repository_is_refused() {
        let (shared, _, _dir) = setup();

        let reply = Session::new().handle(
            &shared,
            &hello_body(Path::new("/nonexistent-repo"), "secret", 1, 1),
            NOW,
        );

        assert_eq!(code(&reply), ErrorCode::PolicyDenied);
    }

    #[test]
    fn hello_from_a_linked_worktree_is_the_same_repository() {
        let (shared, root, _dir) = setup();
        let git_dir = root.join(".git/worktrees/linked");
        fs::create_dir_all(&git_dir).unwrap();
        fs::write(git_dir.join("commondir"), "../..\n").unwrap();
        let linked = root.parent().unwrap().join("linked");
        fs::create_dir_all(&linked).unwrap();
        fs::write(
            linked.join(".git"),
            format!("gitdir: {}\n", git_dir.display()),
        )
        .unwrap();

        let reply = Session::new().handle(&shared, &hello_body(&linked, "secret", 1, 1), NOW);

        assert_eq!(reply.response.status, Status::Ok);
    }

    #[test]
    fn a_request_before_hello_is_unauthorized() {
        let reply = Session::new().handle(&setup().0, &status_body(1, "status", NOW + 1), NOW);

        assert_eq!(code(&reply), ErrorCode::UnauthorizedPeer);
        assert!(reply.close);
    }

    #[test]
    fn an_authenticated_status_request_is_served() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &status_body(1, "status", NOW + 1), NOW);

        assert_eq!(reply.response.status, Status::Ok);
        assert_eq!(reply.response.operation_id, "s");
        assert_eq!(reply.response.result.unwrap()["state"], "serving");
    }

    #[test]
    fn status_answers_the_search_path_of_the_serve_environment() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &status_body(1, "status", NOW + 1), NOW);

        let expected = std::env::var_os("PATH").map(|v| v.to_string_lossy().into_owned());
        assert_eq!(
            reply.response.result.unwrap()["search_path"],
            json!(expected)
        );
    }

    #[test]
    fn shutdown_before_hello_is_unauthorized_and_requests_no_stop() {
        let mut session = Session::new();

        let reply = session.handle(&setup().0, &status_body(1, "shutdown", NOW + 1), NOW);

        assert_eq!(code(&reply), ErrorCode::UnauthorizedPeer);
        assert!(!session.stop_requested());
    }

    #[test]
    fn an_authenticated_shutdown_answers_the_pid_and_requests_the_stop() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);
        assert!(!session.stop_requested());

        let reply = session.handle(&shared, &status_body(1, "shutdown", NOW + 1), NOW);

        assert_eq!(reply.response.status, Status::Ok);
        let result = reply.response.result.unwrap();
        assert_eq!(result["state"], "stopping");
        assert_eq!(result["pid"], std::process::id());
        assert!(reply.close);
        assert!(session.stop_requested());
    }

    #[test]
    fn hello_lists_shutdown_among_the_features() {
        let (shared, root, _dir) = setup();

        let reply = Session::new().handle(&shared, &hello_body(&root, "secret", 1, 1), NOW);

        let features = reply.response.result.unwrap()["features"].clone();
        assert!(
            features.as_array().unwrap().contains(&json!("shutdown")),
            "{features}"
        );
    }

    #[test]
    fn an_unknown_operation_is_named() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &status_body(1, "launch", NOW + 1), NOW);

        assert_eq!(code(&reply), ErrorCode::UnknownOperation);
        assert!(!reply.close);
    }

    #[test]
    fn every_operation_hello_can_list_is_dispatched() {
        let (mut shared, root, _dir) = setup();
        // A state directory makes the supervisor serve its operations; without a payload or a
        // store every operation answers its own refusal, never `unknown_operation`.
        shared.state_dir = Some(root.join(".harness/orchestration/state"));
        let mut operations: Vec<&str> = FEATURES
            .iter()
            .filter(|feature| feature.operation)
            .map(|feature| feature.name)
            .collect();
        if supervisor::Supervisor::supported() {
            operations.extend(supervisor::FEATURES);
        }

        for operation in operations {
            let mut session = authenticated(&shared, &root);
            let reply = session.handle(&shared, &status_body(1, operation, NOW + 1), NOW);
            let unknown = reply
                .response
                .error
                .as_ref()
                .is_some_and(|error| error.code == ErrorCode::UnknownOperation);
            assert!(
                !unknown,
                "hello lists {operation}, but handle does not serve it"
            );
        }
    }

    #[test]
    fn a_capability_feature_is_no_operation() {
        let (mut shared, root, _dir) = setup();
        shared.state_dir = Some(root.join(".harness/orchestration/state"));
        let mut session = authenticated(&shared, &root);

        for feature in FEATURES.iter().filter(|feature| !feature.operation) {
            let reply = session.handle(&shared, &status_body(1, feature.name, NOW + 1), NOW);
            assert_eq!(
                code(&reply),
                ErrorCode::UnknownOperation,
                "{}",
                feature.name
            );
        }
    }

    #[test]
    fn the_features_name_each_operation_once() {
        let mut names: Vec<&str> = FEATURES.iter().map(|feature| feature.name).collect();
        names.extend(supervisor::FEATURES);
        let distinct: std::collections::BTreeSet<&str> = names.iter().copied().collect();
        assert_eq!(distinct.len(), names.len(), "{names:?}");
    }

    #[test]
    fn another_major_after_hello_is_protocol_unsupported() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &status_body(2, "status", NOW + 1), NOW);

        assert_eq!(code(&reply), ErrorCode::ProtocolUnsupported);
    }

    #[test]
    fn an_unknown_request_field_is_malformed_and_keeps_the_operation_id() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);
        let body = serde_json::to_vec(&json!({
            "protocol_version": {"major": 1, "minor": 0},
            "operation_id": "keep-me",
            "operation": "status",
            "request_deadline": NOW + 1,
            "surprise": 1,
        }))
        .unwrap();

        let reply = session.handle(&shared, &body, NOW);

        assert_eq!(code(&reply), ErrorCode::MalformedRequest);
        assert_eq!(reply.response.operation_id, "keep-me");
        assert!(!reply.close);
    }

    #[test]
    fn bytes_that_are_no_json_are_malformed() {
        let reply = Session::new().handle(&setup().0, b"\xff not json", NOW);

        assert_eq!(code(&reply), ErrorCode::MalformedRequest);
        assert_eq!(reply.response.operation_id, "");
    }

    #[test]
    fn a_passed_request_deadline_is_deadline_exceeded() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &status_body(1, "status", NOW - 1), NOW);

        assert_eq!(code(&reply), ErrorCode::DeadlineExceeded);
    }

    #[test]
    fn a_hello_without_a_payload_is_malformed() {
        let body = status_body(1, "hello", NOW + 1);

        let reply = Session::new().handle(&setup().0, &body, NOW);

        assert_eq!(code(&reply), ErrorCode::MalformedRequest);
    }

    fn read_body(payload: Value, expected_revision: Option<u64>) -> Vec<u8> {
        let mut request = json!({
            "protocol_version": {"major": 1, "minor": 0},
            "operation_id": "r",
            "operation": "state.read",
            "request_deadline": NOW + 1,
            "payload": payload,
        });
        if let Some(revision) = expected_revision {
            request["expected_revision"] = json!(revision);
        }
        serde_json::to_vec(&request).unwrap()
    }

    /// A runtime that serves the state directory of a repository whose state was cut over to the
    /// store: the fixture state of the Python 1.x ledger, migrated; the guard removes it.
    fn serving_a_store() -> (Shared, PathBuf, String, TempDir) {
        let (dir, root) = scratch_repository("store");
        let state_dir = root.join(".harness/orchestration/state");
        let fixture =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../state/tests/fixtures/legacy_v3");
        copy_tree(&fixture, &state_dir);
        let generation = fs::read_dir(state_dir.join("generations"))
            .unwrap()
            .map(|entry| entry.unwrap().path())
            .find(|path| path.join("qa-lane/lease.json").exists())
            .unwrap();
        fs::remove_file(generation.join("qa-lane/lease.json")).unwrap();
        for entry in fs::read_dir(generation.join("qa-lane/queue")).unwrap() {
            fs::remove_file(entry.unwrap().path()).unwrap();
        }
        let approval = state::approval::Approval {
            approved_by: "human:operator".to_owned(),
            approved_at: "2026-10-27T09:00:00+00:00".to_owned(),
            reason: "cut the test repository over to the runtime store".to_owned(),
        };
        let outcome = state::migrate::run(&root, &approval).unwrap();
        let mut shared = shared_for(&root);
        shared.autopilot = Arc::new(crate::autopilot::AutopilotController::new(
            Some(state_dir.clone()),
            Some(root.clone()),
        ));
        shared.state_dir = Some(state_dir);
        (shared, root, outcome.authority.store_id, dir)
    }

    fn copy_tree(from: &Path, to: &Path) {
        fs::create_dir_all(to).unwrap();
        for entry in fs::read_dir(from).unwrap() {
            let entry = entry.unwrap();
            let target = to.join(entry.file_name());
            if entry.file_type().unwrap().is_dir() {
                copy_tree(&entry.path(), &target);
            } else {
                fs::copy(entry.path(), target).unwrap();
            }
        }
    }

    #[test]
    fn a_runtime_that_serves_no_state_does_not_know_state_read() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &read_body(json!({}), None), NOW);

        assert_eq!(code(&reply), ErrorCode::NotFound);
    }

    #[test]
    fn before_the_cutover_hello_names_no_store_and_state_read_is_not_found() {
        let (mut shared, root, _dir) = setup();
        shared.state_dir = Some(root.join(".harness/orchestration/state"));
        let mut session = Session::new();

        let hello = session.handle(&shared, &hello_body(&root, "secret", 1, 1), NOW);
        let reply = session.handle(
            &shared,
            &read_body(json!({"collections": ["batches"]}), None),
            NOW,
        );

        let result = hello.response.result.unwrap();
        assert_eq!(result["store_id"], Value::Null);
        assert_eq!(
            result["features"],
            json!(["status", "shutdown", "runtime.attach", "runtime.release"])
        );
        assert_eq!(code(&reply), ErrorCode::NotFound);
    }

    #[test]
    fn after_the_cutover_hello_names_the_store_and_state_read_answers_records_and_the_revision() {
        let (shared, root, store_id, _dir) = serving_a_store();
        let mut session = Session::new();

        let hello = session.handle(&shared, &hello_body(&root, "secret", 1, 1), NOW);
        let reply = session.handle(
            &shared,
            &read_body(
                json!({"collections": ["batches"], "paths": ["plans/nobody.json"]}),
                Some(1),
            ),
            NOW,
        );

        let result = hello.response.result.unwrap();
        assert_eq!(result["store_id"], store_id.as_str());
        let mut features = vec![
            "status",
            "shutdown",
            "runtime.attach",
            "runtime.release",
            "state.read",
            "state.write",
            "state.validate",
            "qa.lane.inspect",
            "state.recovery",
            "state.bugfix",
            "qa.evidence.verify",
            "worktree.create",
            "worktree.remove",
            "worktree.commit",
            "worktree.rebase",
            "worktree.merge",
            "autopilot.start",
            "autopilot.status",
            "autopilot.stop",
            "saga.status",
        ];
        // The supervisor serves its operations where the platform supervises processes.
        if supervisor::Supervisor::supported() {
            features.extend(supervisor::FEATURES);
        }
        assert_eq!(result["features"], json!(features));
        assert_eq!(reply.response.status, Status::Ok);
        assert_eq!(reply.response.revision, Some(1));
        let records = &reply.response.result.unwrap()["records"];
        assert_eq!(records.as_object().unwrap().len(), 1);
    }

    #[test]
    fn a_stale_revision_is_a_retryable_revision_conflict() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &read_body(json!({}), Some(9)), NOW);

        assert_eq!(code(&reply), ErrorCode::RevisionConflict);
        assert!(reply.response.error.unwrap().retryable);
    }

    fn write_body(id: &str, mutations: Value) -> Vec<u8> {
        serde_json::to_vec(&json!({
            "protocol_version": {"major": 1, "minor": 1},
            "operation_id": id,
            "operation": "state.write",
            "request_deadline": NOW + 1,
            "payload": {"mutations": mutations},
        }))
        .unwrap()
    }

    #[test]
    fn a_runtime_that_serves_no_state_does_not_know_state_write() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &write_body("w", json!([])), NOW);

        assert_eq!(code(&reply), ErrorCode::NotFound);
    }

    #[test]
    fn state_write_commits_and_answers_the_revisions_and_the_audit_revision() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated(&shared, &root);
        let mutation = json!([{
            "op": "create",
            "path": "reports/r1.json",
            "content": "{\n  \"a\": 1\n}\n",
        }]);

        let reply = session.handle(&shared, &write_body("w", mutation.clone()), NOW);
        let repeat = session.handle(&shared, &write_body("w", mutation), NOW);

        assert_eq!(reply.response.status, Status::Ok);
        assert_eq!(reply.response.revision, Some(2));
        let result = reply.response.result.unwrap();
        assert_eq!(result["revisions"]["reports/r1.json"], 1);
        assert_eq!(repeat.response.revision, Some(2));
        assert_eq!(repeat.response.result.unwrap(), result);
    }

    fn validate_body(payload: Value) -> Vec<u8> {
        serde_json::to_vec(&json!({
            "protocol_version": {"major": 1, "minor": 1},
            "operation_id": "v",
            "operation": "state.validate",
            "request_deadline": NOW + 1,
            "payload": payload,
        }))
        .unwrap()
    }

    #[test]
    fn state_validate_answers_the_mode_and_refuses_a_payload_it_does_not_define() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated(&shared, &root);

        let ordinary = session.handle(&shared, &validate_body(json!({})), NOW);
        let full = session.handle(&shared, &validate_body(json!({"full": true})), NOW);
        let unknown = session.handle(&shared, &validate_body(json!({"deep": true})), NOW);
        let not_boolean = session.handle(&shared, &validate_body(json!({"full": "yes"})), NOW);

        assert_eq!(ordinary.response.result.unwrap()["mode"], "incremental");
        let full = full.response.result.unwrap();
        assert_eq!(
            (full["mode"].as_str(), full["valid"].as_bool()),
            (Some("full"), Some(true))
        );
        assert_eq!(code(&unknown), ErrorCode::MalformedRequest);
        assert_eq!(code(&not_boolean), ErrorCode::MalformedRequest);
    }

    #[test]
    fn a_refused_state_write_answers_the_typed_error_of_the_store() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(
            &shared,
            &write_body(
                "w",
                json!([{"op": "create", "path": "audit/x.json", "content": "{}\n"}]),
            ),
            NOW,
        );

        assert_eq!(code(&reply), ErrorCode::MalformedRequest);
        assert!(!reply.close);
    }

    /// A session whose `hello` negotiated exactly the protocol minor `minor`.
    fn authenticated_at(shared: &Shared, root: &Path, minor: u32) -> Session {
        let version = json!({"major": 1, "minor": minor});
        let body = serde_json::to_vec(&json!({
            "protocol_version": version,
            "operation_id": "h",
            "operation": "hello",
            "request_deadline": NOW + 1,
            "payload": {
                "protocol": {"min": version, "max": version},
                "client_version": "1",
                "repo_root": root,
                "token": "secret",
            },
        }))
        .unwrap();
        let mut session = Session::new();
        let reply = session.handle(shared, &body, NOW);
        assert_eq!(
            reply.response.result.unwrap()["protocol"]["minor"],
            json!(minor)
        );
        session
    }

    fn worktree_body(operation: &str, payload: Value) -> Vec<u8> {
        serde_json::to_vec(&json!({
            "protocol_version": {"major": 1, "minor": 8},
            "operation_id": "t",
            "operation": operation,
            "request_deadline": NOW + 1,
            "payload": payload,
        }))
        .unwrap()
    }

    #[test]
    fn the_worktree_operations_are_routed_to_their_own_refusals() {
        let (mut shared, root, _dir) = setup();
        shared.state_dir = Some(root.join(state::migrate::STATE_REL));
        let mut session = authenticated_at(&shared, &root, 8);
        let outside = json!({"path": root.join("elsewhere")});

        let unknown_field = session.handle(
            &shared,
            &worktree_body("worktree.create", json!({"surprise": true})),
            NOW,
        );
        let removed = session.handle(&shared, &worktree_body("worktree.remove", outside), NOW);

        assert_eq!(code(&unknown_field), ErrorCode::MalformedRequest);
        assert!(!unknown_field.close);
        assert_eq!(code(&removed), ErrorCode::PolicyDenied);
        assert!(!removed.close);
    }

    #[test]
    fn a_worktree_operation_of_a_runtime_that_serves_no_state_is_an_invariant_violation() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated_at(&shared, &root, 8);
        let payload = json!({"path": root.join(".harness/.sandboxes/worktrees/issue-1")});

        let reply = session.handle(&shared, &worktree_body("worktree.remove", payload), NOW);

        assert_eq!(code(&reply), ErrorCode::InvariantViolation);
        assert_eq!(
            reply.response.error.unwrap().domain,
            FailureDomain::EnvironmentPreparation
        );
    }

    #[test]
    fn a_worktree_operation_from_an_older_protocol_minor_is_protocol_unsupported() {
        let (mut shared, root, _dir) = setup();
        shared.state_dir = Some(root.join(state::migrate::STATE_REL));
        let mut session = authenticated_at(&shared, &root, 7);

        for operation in ["worktree.create", "worktree.remove"] {
            let reply = session.handle(&shared, &worktree_body(operation, json!({})), NOW);

            assert_eq!(code(&reply), ErrorCode::ProtocolUnsupported, "{operation}");
            let facts = reply.response.error.unwrap().facts;
            assert_eq!(facts["negotiated_minor"], 7);
            assert_eq!(facts["required_minor"], 8);
        }
    }

    #[test]
    fn a_worktree_change_from_protocol_minor_8_is_protocol_unsupported() {
        let (mut shared, root, _dir) = setup();
        shared.state_dir = Some(root.join(state::migrate::STATE_REL));
        let mut session = authenticated_at(&shared, &root, 8);

        for operation in ["worktree.commit", "worktree.rebase", "worktree.merge"] {
            let reply = session.handle(&shared, &worktree_body(operation, json!({})), NOW);

            assert_eq!(code(&reply), ErrorCode::ProtocolUnsupported, "{operation}");
            let facts = reply.response.error.unwrap().facts;
            assert_eq!(facts["negotiated_minor"], 8);
            assert_eq!(facts["required_minor"], 9);
        }
    }

    #[test]
    fn a_worktree_commit_is_routed_to_its_own_refusals() {
        let (mut shared, root, _dir) = setup();
        shared.state_dir = Some(root.join(state::migrate::STATE_REL));
        let mut session = authenticated_at(&shared, &root, 9);
        let outside = json!({"path": root.join("elsewhere"), "message": "feat: x"});

        let unknown_field = session.handle(
            &shared,
            &worktree_body("worktree.commit", json!({"surprise": true})),
            NOW,
        );
        let denied = session.handle(&shared, &worktree_body("worktree.commit", outside), NOW);

        assert_eq!(code(&unknown_field), ErrorCode::MalformedRequest);
        assert_eq!(code(&denied), ErrorCode::PolicyDenied);
        assert!(!denied.close);
        for operation in ["worktree.rebase", "worktree.merge"] {
            let payload = json!({"path": root.join("elsewhere"), "action": "abort"});
            let denied = session.handle(&shared, &worktree_body(operation, payload), NOW);
            assert_eq!(code(&denied), ErrorCode::PolicyDenied, "{operation}");
        }
    }

    #[test]
    fn an_unknown_payload_field_of_state_read_is_malformed() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated(&shared, &root);

        let reply = session.handle(&shared, &read_body(json!({"surprise": true}), None), NOW);

        assert_eq!(code(&reply), ErrorCode::MalformedRequest);
        assert!(!reply.close);
    }

    #[test]
    fn autopilot_and_saga_operations_require_protocol_minor_11() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated_at(&shared, &root, 10);

        for operation in [
            "autopilot.start",
            "autopilot.status",
            "autopilot.stop",
            "saga.status",
        ] {
            let reply = session.handle(&shared, &worktree_body(operation, json!({})), NOW);
            assert_eq!(code(&reply), ErrorCode::ProtocolUnsupported, "{operation}");
            let facts = reply.response.error.unwrap().facts;
            assert_eq!(facts["negotiated_minor"], 10);
            assert_eq!(facts["required_minor"], 11);
        }
    }

    #[test]
    fn autopilot_and_saga_operations_refuse_runtime_without_store() {
        let (shared, root, _dir) = setup();
        let mut session = authenticated_at(&shared, &root, 11);

        for operation in [
            "autopilot.start",
            "autopilot.status",
            "autopilot.stop",
            "saga.status",
        ] {
            let reply = session.handle(&shared, &worktree_body(operation, json!({})), NOW);
            assert_eq!(code(&reply), ErrorCode::NotFound, "{operation}");
            assert!(!reply.close);
        }
    }

    #[test]
    fn autopilot_and_saga_operations_route_through_session_on_serving_store() {
        let (shared, root, _, _dir) = serving_a_store();
        let mut session = authenticated_at(&shared, &root, 11);

        let status = session.handle(&shared, &worktree_body("autopilot.status", json!({})), NOW);
        assert_eq!(status.response.status, Status::Ok);
        assert_eq!(status.response.result.unwrap()["running"], false);

        let stopped = session.handle(&shared, &worktree_body("autopilot.stop", json!({})), NOW);
        assert_eq!(stopped.response.status, Status::Ok);

        let sagas = session.handle(&shared, &worktree_body("saga.status", json!({})), NOW);
        assert_eq!(sagas.response.status, Status::Ok);
        assert!(sagas.response.result.unwrap()["incomplete_sagas"].is_array());

        let filtered = session.handle(
            &shared,
            &worktree_body("saga.status", json!({"contour": "epic_autopilot"})),
            NOW,
        );
        assert_eq!(filtered.response.status, Status::Ok);

        let bad_contour = session.handle(
            &shared,
            &worktree_body("saga.status", json!({"contour": "nonexistent"})),
            NOW,
        );
        assert_eq!(code(&bad_contour), ErrorCode::MalformedRequest);

        // Without approval_policy="auto_pilot", autopilot.start is denied cleanly.
        let denied = session.handle(
            &shared,
            &worktree_body(
                "autopilot.start",
                json!({
                    "epic_id": "1590",
                    "integration_branch": "integration/demo",
                    "base_branch": "master",
                    "tickets": [],
                }),
            ),
            NOW,
        );
        assert_eq!(code(&denied), ErrorCode::PolicyDenied);
    }
}
