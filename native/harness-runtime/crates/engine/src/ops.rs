//! The engine sequences of the runtime over `&dyn Engine`: observe, launch and its rollback,
//! inspect, objects, remove, stop, kill and logs. None of them lists or removes a volume.

use std::fs::{self, File};
use std::io::{self, Read};
use std::net::{Ipv4Addr, SocketAddr, ToSocketAddrs};
use std::path::{Path, PathBuf};
use std::thread;
use std::time::{Duration, Instant};

use serde_json::{Map, Value};

use crate::argv::{self, Spec};
use crate::facts::{self, Mode};
use crate::plan::{LABEL_DISPATCH, LABEL_EXECUTION, LABEL_REPOSITORY, Plan};
use crate::{ENGINE_TIMEOUT, Engine, Kind};

fn strings(parts: &[&str]) -> Vec<String> {
    parts.iter().map(|part| (*part).to_owned()).collect()
}

/// Whether an object id would reach the engine CLI as an option instead of an id.
pub fn flag_like(id: &str) -> bool {
    id.starts_with('-')
}

fn refused_id(id: &str) -> String {
    format!("refused object id {id:?}: it looks like an option")
}

fn ask(engine: &dyn Engine, argv: &[String]) -> (bool, String, bool) {
    let answer = engine.run(argv, ENGINE_TIMEOUT);
    (answer.ok(), answer.output(), answer.answered)
}

/// Why `observe` refuses a plan.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Refusal {
    /// The engine did not answer `info`.
    Unavailable,
    /// The engine runs in a mode the executor does not support, or is another engine.
    Unsupported,
    /// A plan image is not present in the engine.
    MissingImage,
}

/// One reason `observe` found, with its remedy.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Blocker {
    pub refusal: Refusal,
    pub reason: String,
    pub remedy: String,
}

/// What the engine says about a plan, read-only.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Observation {
    pub engine: Kind,
    pub mode: Mode,
    pub selinux: bool,
    pub environment_id: String,
    pub worker_image_id: Option<String>,
    pub proxy_image_id: Option<String>,
    pub blockers: Vec<Blocker>,
}

fn image(engine: &dyn Engine, tag: &str, blockers: &mut Vec<Blocker>) -> Option<String> {
    let name = engine.kind().as_str();
    let (ok, output, _) = ask(
        engine,
        &strings(&[name, "image", "inspect", "--format", "{{.Id}}", tag]),
    );
    let id = if ok { facts::image_id(&output) } else { None };
    if id.is_none() {
        blockers.push(Blocker {
            refusal: Refusal::MissingImage,
            reason: format!(
                "image {tag} is not present in the {name} engine; the harness never builds or \
                 pulls images"
            ),
            remedy: format!(
                "build or pull {tag} yourself, then repeat dispatch preflight and propose"
            ),
        });
    }
    id
}

/// The engine mode, SELinux flag, identity and image ids the plan names; it only reads state.
pub fn observe(engine: &dyn Engine, plan: &Plan) -> Observation {
    let name = engine.kind().as_str();
    let mut blockers = Vec::new();
    let mut observation = Observation {
        engine: engine.kind(),
        mode: Mode::Unavailable,
        selinux: false,
        environment_id: String::new(),
        worker_image_id: None,
        proxy_image_id: None,
        blockers: Vec::new(),
    };
    let (ok, output, _) = ask(engine, &strings(&[name, "info", "--format", "{{json .}}"]));
    if !ok {
        blockers.push(Blocker {
            refusal: Refusal::Unavailable,
            reason: format!("the {name} engine is unavailable: {output}"),
            remedy: format!(
                "start the {name} engine and let harness-runtime reach the {name} CLI, then \
                 repeat dispatch preflight"
            ),
        });
        observation.blockers = blockers;
        return observation;
    }
    let info = serde_json::from_str::<Value>(&output).unwrap_or(Value::Null);
    let found = match engine.kind() {
        Kind::Docker => facts::docker_facts(&info),
        Kind::Podman => facts::podman_facts(&info),
    };
    match found {
        None => {
            observation.mode = Mode::Unknown;
            blockers.push(Blocker {
                refusal: Refusal::Unsupported,
                reason: format!("the {name} engine mode cannot be determined from {name} info"),
                remedy: format!(
                    "use a matching engine: the {name} CLI must answer as {name}; a \
                     docker-compatible shim or another engine is not supported"
                ),
            });
        }
        Some(found) => {
            observation.mode = found.mode;
            observation.selinux = found.selinux;
            observation.environment_id = found.environment_id;
            let unsupported = match found.mode {
                Mode::UsernsRemap => Some((
                    "Docker user namespace remapping is not supported by the container executor",
                    "run harness-runtime against a Docker daemon without userns-remap, or \
                     against rootless Docker or Podman",
                )),
                Mode::Remote => Some((
                    "remote Podman is not supported by the container executor",
                    "use a local Podman: the plan's mounts are paths of the runtime's own host",
                )),
                _ => None,
            };
            if let Some((reason, remedy)) = unsupported {
                blockers.push(Blocker {
                    refusal: Refusal::Unsupported,
                    reason: reason.to_owned(),
                    remedy: remedy.to_owned(),
                });
            }
        }
    }
    observation.worker_image_id = image(engine, &plan.worker_image, &mut blockers);
    observation.proxy_image_id = plan
        .proxy_image
        .as_deref()
        .and_then(|tag| image(engine, tag, &mut blockers));
    observation.blockers = blockers;
    observation
}

/// The kind of an engine object.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum ObjectKind {
    Container,
    Network,
}

impl ObjectKind {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Container => "container",
            Self::Network => "network",
        }
    }

    pub fn parse(text: &str) -> Option<Self> {
        [Self::Container, Self::Network]
            .into_iter()
            .find(|kind| kind.as_str() == text)
    }
}

/// The objects a launch creates, by name, in creation order: network, sidecar, worker.
pub fn planned_objects(plan: &Plan, dispatch_id: &str) -> Vec<(ObjectKind, String)> {
    let mut objects = Vec::new();
    if !plan.hosts.is_empty() {
        objects.push((ObjectKind::Network, argv::network_name(dispatch_id)));
        if plan.engine == Kind::Podman {
            objects.push((
                ObjectKind::Network,
                argv::egress_network_name(&argv::container_name(dispatch_id)),
            ));
        }
        objects.push((ObjectKind::Container, argv::proxy_name(dispatch_id)));
    }
    objects.push((ObjectKind::Container, argv::container_name(dispatch_id)));
    objects
}

/// The ids of a started launch.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Launched {
    pub worker_id: String,
    pub proxy_id: Option<String>,
}

/// A failed launch: the stage, the engine's answer, the objects attempted and what their
/// removal, newest first, did.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct LaunchFailure {
    pub stage: String,
    pub detail: String,
    pub objects: Vec<(ObjectKind, String)>,
    pub removals: Vec<String>,
}

impl std::fmt::Display for LaunchFailure {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.detail)?;
        if !self.removals.is_empty() {
            write!(f, "; {}", self.removals.join("; "))?;
        }
        Ok(())
    }
}

impl std::error::Error for LaunchFailure {}

/// One step in the `container_launch` saga contour (ADR 0054).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum LaunchStep {
    CreateNetwork,
    StartSidecar,
    StartWorker,
    Attach,
    Teardown,
}

impl LaunchStep {
    #[must_use]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::CreateNetwork => "create_network",
            Self::StartSidecar => "start_sidecar",
            Self::StartWorker => "start_worker",
            Self::Attach => "attach",
            Self::Teardown => "teardown",
        }
    }
}

/// Callback hook recording `container_launch` saga steps around engine calls (ADR 0054).
pub trait LaunchJournal {
    /// Record step intent before invoking the engine command.
    fn begin_step(&mut self, _step: LaunchStep, _object: Option<&(ObjectKind, String)>) {}
    /// Record successful completion of the step.
    fn complete_step(&mut self, _step: LaunchStep, _detail: &str) {}
    /// Record failure of the step.
    fn fail_step(&mut self, _step: LaunchStep, _detail: &str) {}
    /// Record the outcome of removing one object during teardown or rollback.
    fn record_teardown(&mut self, _object: &(ObjectKind, String), _ok: bool, _detail: &str) {}
}

/// No-op journal used by the non-journaled compatibility wrappers (`launch`, `sidecar`, `rollback`).
pub struct NoopJournal;

impl LaunchJournal for NoopJournal {}

/// Remove `objects` by name, newest first, recording each step through `journal`.
///
/// An object the engine itself reports as already missing (`gone`) counts as successfully removed
/// for idempotent retries after a partial teardown.
pub fn teardown_objects(
    engine: &dyn Engine,
    objects: &[(ObjectKind, String)],
    journal: &mut dyn LaunchJournal,
) -> Vec<String> {
    let name = engine.kind().as_str();
    journal.begin_step(LaunchStep::Teardown, None);
    let mut all_ok = true;
    let mut messages = Vec::with_capacity(objects.len());
    for (kind, object) in objects.iter().rev() {
        let argv = match kind {
            ObjectKind::Container => strings(&[name, "rm", "--force", object]),
            ObjectKind::Network => strings(&[name, "network", "rm", object]),
        };
        let (ok, detail, answered) = ask(engine, &argv);
        let absent = !ok && gone(&detail, answered);
        let settled = ok || absent;
        if !settled {
            all_ok = false;
        }
        journal.record_teardown(&(*kind, object.clone()), settled, &detail);
        let message = if ok {
            format!("{} {object} was removed", kind.as_str())
        } else if absent {
            format!("{} {object} was already absent", kind.as_str())
        } else {
            format!("removing {} {object} failed: {detail}", kind.as_str())
        };
        messages.push(message);
    }
    let summary = messages.join("; ");
    if all_ok {
        journal.complete_step(LaunchStep::Teardown, &summary);
    } else {
        journal.fail_step(LaunchStep::Teardown, &summary);
    }
    messages
}

/// Remove `objects` by name, newest first; best effort, each result is evidence only.
pub fn rollback(engine: &dyn Engine, objects: &[(ObjectKind, String)]) -> Vec<String> {
    teardown_objects(engine, objects, &mut NoopJournal)
}

struct Staged<'a> {
    engine: &'a dyn Engine,
    objects: Vec<(ObjectKind, String)>,
    journal: &'a mut dyn LaunchJournal,
}

impl Staged<'_> {
    /// Fail `stage` before its command runs: remove what the earlier stages created.
    fn fail(&mut self, step: LaunchStep, stage: &str, detail: &str) -> LaunchFailure {
        let message = format!("{stage} failed: {detail}");
        self.journal.fail_step(step, &message);
        let removals = teardown_objects(self.engine, &self.objects, self.journal);
        LaunchFailure {
            stage: stage.to_owned(),
            detail: message,
            removals,
            objects: self.objects.clone(),
        }
    }

    fn run(
        &mut self,
        step: LaunchStep,
        stage: &str,
        argv: &[String],
        creates: Option<(ObjectKind, String)>,
        returns_id: bool,
    ) -> Result<String, LaunchFailure> {
        // An object and its journal intent are recorded before its command runs: a failed command
        // or process crash may still leave the object behind.
        self.journal.begin_step(step, creates.as_ref());
        self.objects.extend(creates);
        let (ok, output, _) = ask(self.engine, argv);
        let detail = if !ok {
            Some(format!("{stage} failed: {output}"))
        } else if returns_id && !facts::is_object_id(&output) {
            Some(format!("{stage} returned no container id: {output:?}"))
        } else {
            None
        };
        match detail {
            None => {
                self.journal.complete_step(step, &output);
                Ok(output)
            }
            Some(detail) => {
                self.journal.fail_step(step, &detail);
                let removals = teardown_objects(self.engine, &self.objects, self.journal);
                Err(LaunchFailure {
                    stage: stage.to_owned(),
                    detail,
                    removals,
                    objects: self.objects.clone(),
                })
            }
        }
    }
}

/// The run-wide sidecar of a plan with hosts: its objects in creation order and the sidecar id.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Sidecar {
    pub proxy_id: Option<String>,
    pub objects: Vec<(ObjectKind, String)>,
}

/// The IPv4 address the host resolves for each upstream proxy name of the runtime's own
/// environment. A name the host cannot resolve is left out: the sidecar then reports the
/// unreachable upstream itself.
pub(crate) fn host_upstream_proxies() -> Vec<(String, Ipv4Addr)> {
    let mut found: Vec<(String, Ipv4Addr)> = Vec::new();
    for name in argv::PROXY_URL_ENV_NAMES {
        let Some((host, port)) = std::env::var(name)
            .ok()
            .and_then(|url| argv::upstream_proxy_host(&url))
        else {
            continue;
        };
        if found.iter().any(|(known, _)| *known == host) {
            continue;
        }
        let address = (host.as_str(), port)
            .to_socket_addrs()
            .ok()
            .and_then(|mut all| {
                all.find_map(|address| match address {
                    SocketAddr::V4(v4) => Some(*v4.ip()),
                    SocketAddr::V6(_) => None,
                })
            });
        if let Some(address) = address {
            found.push((host, address));
        }
    }
    found
}

/// The sidecar stage of the objects named after `base`, only when the plan has hosts: the
/// internal network, the sidecar on it, its external network, its start.
fn stage_sidecar(
    staged: &mut Staged<'_>,
    spec: &Spec<'_>,
    base: &str,
) -> Result<Option<String>, LaunchFailure> {
    if spec.plan.hosts.is_empty() {
        return Ok(None);
    }
    let engine = staged.engine;
    let name = engine.kind().as_str();
    staged.run(
        LaunchStep::CreateNetwork,
        &format!("{name} network create"),
        &argv::network_argv(spec, base),
        Some((ObjectKind::Network, argv::internal_network_name(base))),
        false,
    )?;
    // The default Podman bridge has DNS disabled. A proxy attached only to that bridge and an
    // internal network would query the internal-only DNS and fail to resolve allowed hosts.
    let external_network = if engine.kind() == Kind::Podman {
        let network = argv::egress_network_name(base);
        staged.run(
            LaunchStep::CreateNetwork,
            &format!("{name} network create (egress)"),
            &argv::egress_network_argv(spec, base),
            Some((ObjectKind::Network, network.clone())),
            false,
        )?;
        network
    } else {
        engine.kind().default_network().to_owned()
    };
    let stage = format!("{name} create (egress proxy)");
    let proxy = argv::proxy_argv(spec, base, &engine.upstream_proxies())
        .map_err(|detail| staged.fail(LaunchStep::StartSidecar, &stage, &detail))?;
    let id = staged.run(
        LaunchStep::StartSidecar,
        &stage,
        &proxy,
        Some((ObjectKind::Container, argv::sidecar_name(base))),
        true,
    )?;
    staged.run(
        LaunchStep::StartSidecar,
        &format!("{name} network connect"),
        &strings(&[name, "network", "connect", &external_network, &id]),
        None,
        false,
    )?;
    staged.run(
        LaunchStep::StartSidecar,
        &format!("{name} start (egress proxy)"),
        &strings(&[name, "start", &id]),
        None,
        false,
    )?;
    Ok(Some(id))
}

/// Create and start the sidecar and internal network of `base` while recording steps via `journal`.
///
/// # Errors
/// The first failed stage, after journaled teardown of all attempted objects.
pub fn sidecar_journaled(
    engine: &dyn Engine,
    spec: &Spec<'_>,
    base: &str,
    journal: &mut dyn LaunchJournal,
) -> Result<Sidecar, LaunchFailure> {
    let mut staged = Staged {
        engine,
        objects: Vec::new(),
        journal,
    };
    let proxy_id = stage_sidecar(&mut staged, spec, base)?;
    Ok(Sidecar {
        proxy_id,
        objects: staged.objects,
    })
}

/// Create and start the sidecar and internal network of the objects named after `base` once,
/// for a whole QA run; a plan without hosts creates nothing. Any failure removes what it created.
///
/// # Errors
/// The first failed stage, after the rollback.
pub fn sidecar(engine: &dyn Engine, spec: &Spec<'_>, base: &str) -> Result<Sidecar, LaunchFailure> {
    sidecar_journaled(engine, spec, base, &mut NoopJournal)
}

/// Create and start the dispatch's objects detached while recording steps via `journal`.
///
/// # Errors
/// The first failed stage, after journaled teardown of all attempted objects.
pub fn launch_journaled(
    engine: &dyn Engine,
    spec: &Spec<'_>,
    journal: &mut dyn LaunchJournal,
) -> Result<Launched, LaunchFailure> {
    let name = engine.kind().as_str();
    let dispatch = &spec.labels.dispatch;
    let mut staged = Staged {
        engine,
        objects: Vec::new(),
        journal,
    };
    let proxy_id = stage_sidecar(&mut staged, spec, &argv::container_name(dispatch))?;
    let stage = format!("{name} create");
    let create = argv::create_argv(spec)
        .map_err(|detail| staged.fail(LaunchStep::StartWorker, &stage, &detail))?;
    let worker_id = staged.run(
        LaunchStep::StartWorker,
        &stage,
        &create,
        Some((ObjectKind::Container, argv::container_name(dispatch))),
        true,
    )?;
    staged.run(
        LaunchStep::StartWorker,
        &format!("{name} start"),
        &strings(&[name, "start", &worker_id]),
        None,
        false,
    )?;
    Ok(Launched {
        worker_id,
        proxy_id,
    })
}

/// Create and start the dispatch's objects detached; any failure removes what it created.
///
/// The sidecar comes first and only when the plan has hosts: its internal network, the sidecar
/// on it, the default network, its start. The worker is last.
///
/// # Errors
/// The first failed stage, after the rollback.
pub fn launch(engine: &dyn Engine, spec: &Spec<'_>) -> Result<Launched, LaunchFailure> {
    launch_journaled(engine, spec, &mut NoopJournal)
}

fn word_byte(byte: u8) -> bool {
    byte.is_ascii_alphanumeric() || byte == b'_'
}

fn bounded_before(text: &[u8], at: usize) -> bool {
    at == 0 || !word_byte(text[at - 1])
}

fn bounded_after(text: &[u8], at: usize) -> bool {
    at >= text.len() || !word_byte(text[at])
}

/// The engine's own wording for an object it does not know: `no such container|network|object`,
/// or `container|network <name> not found`. A daemon it cannot reach says `no such file`.
fn names_missing_object(detail: &str) -> bool {
    let lower = detail.to_ascii_lowercase();
    let text = lower.as_bytes();
    let starts = |needle: &str| {
        lower
            .match_indices(needle)
            .map(|(at, _)| at)
            .filter(|at| bounded_before(text, *at))
            .collect::<Vec<_>>()
    };
    let no_such = starts("no such ").into_iter().any(|at| {
        let rest = &lower[at + "no such ".len()..];
        ["container", "network", "object"]
            .iter()
            .any(|noun| rest.starts_with(noun) && bounded_after(rest.as_bytes(), noun.len()))
    });
    let not_found = ["container ", "network "].iter().any(|noun| {
        starts(noun).into_iter().any(|at| {
            let rest = &lower[at + noun.len()..];
            let end = rest.find(char::is_whitespace).unwrap_or(rest.len());
            let after = &rest[end..];
            end > 0
                && after.starts_with(" not found")
                && bounded_after(after.as_bytes(), " not found".len())
        })
    });
    no_such || not_found
}

/// Whether the engine itself said the object does not exist; a CLI that did not answer never did.
pub fn gone(detail: &str, answered: bool) -> bool {
    answered && names_missing_object(detail)
}

/// The state of a worker container.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum WorkerState {
    Running,
    Exited,
    /// The engine has no such container.
    Missing,
    /// An engine failure, an unreadable answer or a state that proves nothing.
    Unknown,
}

/// What the engine says about one worker container: the only proof that it stopped.
#[derive(Clone, Debug, PartialEq)]
pub struct Inspection {
    pub state: WorkerState,
    pub exit_code: Option<i64>,
    pub finished_at: Option<String>,
    pub oom_killed: Option<bool>,
    pub labels: Option<Map<String, Value>>,
}

impl Inspection {
    fn of(state: WorkerState) -> Self {
        Self {
            state,
            exit_code: None,
            finished_at: None,
            oom_killed: None,
            labels: None,
        }
    }

    /// The value of one label, if the answer carried labels.
    pub fn label(&self, key: &str) -> Option<&str> {
        self.labels.as_ref()?.get(key)?.as_str()
    }
}

/// Inspect one container by id or name.
pub fn inspect(engine: &dyn Engine, id: &str) -> Inspection {
    if flag_like(id) {
        return Inspection::of(WorkerState::Unknown);
    }
    let name = engine.kind().as_str();
    let (ok, output, answered) = ask(
        engine,
        &strings(&[name, "container", "inspect", "--format", "{{json .}}", id]),
    );
    if !ok {
        return Inspection::of(if gone(&output, answered) {
            WorkerState::Missing
        } else {
            WorkerState::Unknown
        });
    }
    let Ok(info) = serde_json::from_str::<Value>(&output) else {
        return Inspection::of(WorkerState::Unknown);
    };
    let state = info.get("State");
    let status = state.and_then(|s| s.get("Status")).and_then(Value::as_str);
    let labels = match info.get("Config").and_then(|c| c.get("Labels")) {
        Some(Value::Object(labels)) => Some(labels.clone()),
        Some(Value::Null) => Some(Map::new()),
        _ => None,
    };
    let (Some(status), Some(labels)) = (status, labels) else {
        return Inspection::of(WorkerState::Unknown);
    };
    let mut result = Inspection::of(WorkerState::Unknown);
    result.labels = Some(labels);
    match status {
        "running" | "paused" | "restarting" => result.state = WorkerState::Running,
        "exited" | "dead" => {
            let field = |key: &str| state.and_then(|s| s.get(key));
            result.state = WorkerState::Exited;
            result.exit_code = field("ExitCode").and_then(Value::as_i64);
            result.finished_at = field("FinishedAt")
                .and_then(Value::as_str)
                .map(str::to_owned);
            result.oom_killed = field("OOMKilled").and_then(Value::as_bool);
        }
        _ => {}
    }
    result
}

/// The role of an object among the objects of a dispatch. The declaration order is the removal
/// order: worker, then sidecar, then network.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord, serde::Serialize)]
#[serde(rename_all = "lowercase")]
pub enum ObjectRole {
    Worker,
    Proxy,
    Network,
}

impl ObjectRole {
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Worker => "worker",
            Self::Proxy => "proxy",
            Self::Network => "network",
        }
    }
}

/// A role compares equal to its name, so callers that still match the text keep working.
impl PartialEq<&str> for ObjectRole {
    fn eq(&self, other: &&str) -> bool {
        self.as_str() == *other
    }
}

/// One container or network the harness created for a repository.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Object {
    pub engine: Kind,
    pub kind: ObjectKind,
    pub id: String,
    pub name: String,
    pub dispatch: String,
    pub role: ObjectRole,
    /// The engine status of a container; `present` for a network.
    pub state: String,
    /// The `harness.execution` label, absent on objects of the Python executor.
    pub execution: Option<String>,
}

fn listed_ids(engine: &dyn Engine, command: &[&str], filters: &[String]) -> Option<Vec<String>> {
    let mut argv = strings(command);
    argv.extend(strings(&["--quiet", "--no-trunc"]));
    for filter in filters {
        argv.extend(["--filter".to_owned(), filter.clone()]);
    }
    let (ok, output, _) = ask(engine, &argv);
    ok.then(|| output.split_whitespace().map(str::to_owned).collect())
}

/// The role an object name has among the objects of `dispatch`: its worker, sidecar and network,
/// or the command containers, sidecar and network of a QA run `<worker>-qa<attempt>`.
fn role_of(name: &str, dispatch: &str) -> Option<ObjectRole> {
    let worker = argv::container_name(dispatch);
    if name == worker {
        return Some(ObjectRole::Worker);
    }
    if name == argv::proxy_name(dispatch) {
        return Some(ObjectRole::Proxy);
    }
    if name == argv::network_name(dispatch) || name == argv::egress_network_name(&worker) {
        return Some(ObjectRole::Network);
    }
    let rest = name.strip_prefix(&worker)?.strip_prefix("-qa")?;
    let digits = rest.bytes().take_while(u8::is_ascii_digit).count();
    let suffix = rest[digits..].strip_prefix('-')?;
    match (digits, suffix) {
        (0, _) | (_, "") => None,
        (_, "proxy") => Some(ObjectRole::Proxy),
        (_, "net" | "egress-net") => Some(ObjectRole::Network),
        _ => Some(ObjectRole::Worker),
    }
}

fn labelled(
    engine: &dyn Engine,
    kind: ObjectKind,
    ids: &[String],
    repository: &str,
    dispatch_id: Option<&str>,
) -> Option<Vec<Object>> {
    if ids.is_empty() {
        return Some(Vec::new());
    }
    let mut argv = strings(&[engine.kind().as_str(), kind.as_str(), "inspect"]);
    argv.extend(ids.iter().cloned());
    let (ok, output, _) = ask(engine, &argv);
    let inspected = ok
        .then(|| serde_json::from_str::<Value>(&output).ok())
        .flatten()?;
    let container = kind == ObjectKind::Container;
    let (name_key, id_key, labels_key) = if !container && engine.kind() == Kind::Podman {
        ("name", "id", "labels")
    } else {
        ("Name", "Id", "Labels")
    };
    let mut found = Vec::new();
    for item in inspected.as_array()? {
        let labels = if container {
            item.get("Config").and_then(|c| c.get("Labels"))
        } else {
            item.get(labels_key)
        };
        let Some(labels) = labels.and_then(Value::as_object) else {
            continue;
        };
        let Some(dispatch) = labels.get(LABEL_DISPATCH).and_then(Value::as_str) else {
            continue;
        };
        let name = item
            .get(name_key)
            .and_then(Value::as_str)
            .unwrap_or_default()
            .trim_start_matches('/');
        let Some(role) = role_of(name, dispatch) else {
            continue;
        };
        // The engine filter only narrows the search: every object is checked against its labels.
        if labels.get(LABEL_REPOSITORY).and_then(Value::as_str) != Some(repository)
            || dispatch_id.is_some_and(|wanted| wanted != dispatch)
            || (role == ObjectRole::Network) == container
        {
            continue;
        }
        let state = if container {
            item.get("State")
                .and_then(|s| s.get("Status"))
                .and_then(Value::as_str)
                .unwrap_or("unknown")
                .to_owned()
        } else {
            "present".to_owned()
        };
        found.push(Object {
            engine: engine.kind(),
            kind,
            id: item
                .get(id_key)
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_owned(),
            name: name.to_owned(),
            dispatch: dispatch.to_owned(),
            role,
            state,
            execution: labels
                .get(LABEL_EXECUTION)
                .and_then(Value::as_str)
                .map(str::to_owned),
        });
    }
    Some(found)
}

/// The containers and networks the harness created for `repository` (one dispatch if named).
///
/// `None` means the engine could not answer, which is never the same as "nothing is there".
pub fn objects(
    engine: &dyn Engine,
    repository: &str,
    dispatch_id: Option<&str>,
) -> Option<Vec<Object>> {
    let name = engine.kind().as_str();
    let mut filters = vec![format!("label={LABEL_REPOSITORY}={repository}")];
    if let Some(dispatch) = dispatch_id {
        filters.push(format!("label={LABEL_DISPATCH}={dispatch}"));
    }
    let containers = listed_ids(engine, &[name, "ps", "--all"], &filters)?;
    let networks = listed_ids(engine, &[name, "network", "ls"], &filters)?;
    let mut found = labelled(
        engine,
        ObjectKind::Container,
        &containers,
        repository,
        dispatch_id,
    )?;
    found.extend(labelled(
        engine,
        ObjectKind::Network,
        &networks,
        repository,
        dispatch_id,
    )?);
    Some(found)
}

/// Whether the engine knows an object of any kind by this id; `None` when it does not answer.
pub fn exists(engine: &dyn Engine, id: &str) -> Option<bool> {
    if flag_like(id) {
        return None;
    }
    let (ok, detail, answered) = ask(
        engine,
        &strings(&[engine.kind().as_str(), "inspect", "--format", "{{.Id}}", id]),
    );
    if ok {
        Some(true)
    } else if gone(&detail, answered) {
        Some(false)
    } else {
        None
    }
}

/// What a removal did: objects removed, already absent, and refused with a reason.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct Removal {
    pub removed: Vec<String>,
    pub missing: Vec<String>,
    pub failed: Vec<(String, String)>,
}

/// Remove objects dispatch by dispatch: worker, then sidecar, then network.
///
/// The worker goes by a plain `rm`: the engine itself refuses a running container. The sidecar
/// is force-removed only once its dispatch's worker is gone, and a network only after the
/// containers on it. An object already absent is `missing`, so a repeated run is safe.
pub fn remove(engine: &dyn Engine, objects: &[Object]) -> Removal {
    let name = engine.kind().as_str();
    let mut result = Removal::default();
    let mut dispatches: Vec<&str> = Vec::new();
    for item in objects {
        if !dispatches.contains(&item.dispatch.as_str()) {
            dispatches.push(&item.dispatch);
        }
    }
    for dispatch in dispatches {
        let mut group: Vec<&Object> = objects.iter().filter(|o| o.dispatch == dispatch).collect();
        group.sort_by_key(|item| item.role);
        let mut gone_so_far = true;
        for item in group {
            let label = format!("{} {}", item.kind.as_str(), item.name);
            if !gone_so_far {
                result.failed.push((
                    label,
                    "an earlier object of this dispatch is still present".to_owned(),
                ));
                continue;
            }
            if flag_like(&item.id) {
                result.failed.push((label, refused_id(&item.id)));
                gone_so_far = false;
                continue;
            }
            let argv = match item.role {
                ObjectRole::Worker => strings(&[name, "rm", &item.id]),
                ObjectRole::Proxy => strings(&[name, "rm", "--force", &item.id]),
                ObjectRole::Network => strings(&[name, "network", "rm", &item.id]),
            };
            let (ok, detail, answered) = ask(engine, &argv);
            if ok {
                result.removed.push(label);
            } else if gone(&detail, answered) {
                result.missing.push(label);
            } else {
                result.failed.push((label, detail));
                gone_so_far = false;
            }
        }
    }
    result
}

/// `<engine> stop --time <grace>`: the engine signals the worker and waits up to `grace`.
pub fn stop(engine: &dyn Engine, id: &str, grace: Duration) -> (bool, String) {
    if flag_like(id) {
        return (false, refused_id(id));
    }
    let name = engine.kind().as_str();
    let answer = engine.run(
        &strings(&[name, "stop", "--time", &grace.as_secs().to_string(), id]),
        grace + ENGINE_TIMEOUT,
    );
    (answer.ok(), answer.output())
}

/// `<engine> kill`: the worker outlived its stop.
pub fn kill(engine: &dyn Engine, id: &str) -> (bool, String) {
    if flag_like(id) {
        return (false, refused_id(id));
    }
    let (ok, output, _) = ask(engine, &strings(&[engine.kind().as_str(), "kill", id]));
    (ok, output)
}

/// The most of the engine's standard error a failed `logs` reports.
const LOGS_ERROR_LIMIT: u64 = 4 * 1024;

/// The file a stream is written to before it replaces `path`.
fn staging(path: &Path) -> PathBuf {
    let mut staged = path.as_os_str().to_owned();
    staged.push(".streaming");
    PathBuf::from(staged)
}

/// A new or truncated staging file that only its owner can read: the stream may hold values the
/// caller redacts before the file replaces its target.
fn private_file(path: &Path) -> io::Result<File> {
    let mut options = fs::OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    std::os::unix::fs::OpenOptionsExt::mode(&mut options, 0o600);
    options.open(path)
}

/// Run `<engine> logs` with its streams straight in the two staging files and wait for it.
fn stream_logs(engine: &dyn Engine, id: &str, staged: &[PathBuf; 2]) -> io::Result<()> {
    let out = private_file(&staged[0])?;
    let err = private_file(&staged[1])?;
    let argv = strings(&[engine.kind().as_str(), "logs", id]);
    let mut attached = engine.spawn(&argv, out, err).map_err(io::Error::other)?;
    let started = Instant::now();
    let exit = loop {
        match attached.try_wait() {
            Ok(Some(exit)) => break exit,
            Ok(None) if started.elapsed() < ENGINE_TIMEOUT => thread::sleep(crate::POLL),
            Ok(None) => {
                attached.kill();
                return Err(io::Error::new(
                    io::ErrorKind::TimedOut,
                    format!(
                        "{argv:?} did not end in {} seconds",
                        ENGINE_TIMEOUT.as_secs()
                    ),
                ));
            }
            Err(err) => {
                attached.kill();
                return Err(err);
            }
        }
    };
    if exit.code == Some(0) {
        return Ok(());
    }
    let mut detail = Vec::new();
    File::open(&staged[1])?
        .take(LOGS_ERROR_LIMIT)
        .read_to_end(&mut detail)?;
    let detail = String::from_utf8_lossy(&detail);
    let detail = detail.trim();
    Err(io::Error::other(match (detail.is_empty(), exit.code) {
        (false, _) => detail.to_owned(),
        (true, Some(code)) => format!("exit code {code}"),
        (true, None) => "killed by a signal".to_owned(),
    }))
}

/// Save the worker's standard output and error to the two files.
///
/// The bytes go from the engine CLI straight into files beside the targets, without decoding or
/// buffering, and replace the targets only when the CLI succeeded: on an error both targets are
/// unchanged and no staging file remains.
///
/// # Errors
/// The id looks like an option, the engine refused or did not answer in time, or a file could not
/// be written.
pub fn logs(engine: &dyn Engine, id: &str, stdout: &Path, stderr: &Path) -> io::Result<()> {
    if flag_like(id) {
        return Err(io::Error::new(io::ErrorKind::InvalidInput, refused_id(id)));
    }
    let staged = [staging(stdout), staging(stderr)];
    let saved = stream_logs(engine, id, &staged)
        .and_then(|()| fs::rename(&staged[0], stdout))
        .and_then(|()| fs::rename(&staged[1], stderr));
    if saved.is_err() {
        for path in &staged {
            let _ = fs::remove_file(path);
        }
    }
    saved
}
