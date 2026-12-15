//! The exact engine argv of ADR 0025: a one-to-one port of `identity_argv`, `create_argv`,
//! `proxy_argv`, `network_argv` and `mounts`, plus the operation and execution labels, and the
//! foreground `run --rm --init` of one QA command (ADR 0022, section 3).

use std::net::{IpAddr, Ipv4Addr};
use std::path::Path;

use crate::Kind;
use crate::facts::Mode;
use crate::plan::{
    HostUser, LABEL_DISPATCH, LABEL_EXECUTION, LABEL_OPERATION, LABEL_PLAN_DIGEST,
    LABEL_REPOSITORY, Labels, Plan, Requirement,
};

/// The worker's HOME is a tmpfs, so no host home directory is mounted and any image works.
pub const CONTAINER_HOME: &str = "/harness-home";
/// The worker environment the executor sets itself (ADR 0025).
pub const FIXED_ENV: [(&str, &str); 5] = [
    ("HOME", CONTAINER_HOME),
    // Docker creates the parents of nested mount points as root; Git must still trust them.
    ("GIT_CONFIG_COUNT", "1"),
    ("GIT_CONFIG_KEY_0", "safe.directory"),
    ("GIT_CONFIG_VALUE_0", "*"),
    ("HARNESS_EXECUTOR", "docker"),
];
/// Every name a launch sets itself, the QA run settings included: a plan cache variable may not
/// take one (ADR 0032).
pub const RUNTIME_SET_NAMES: [&str; 17] = [
    "HOME",
    "GIT_CONFIG_COUNT",
    "GIT_CONFIG_KEY_0",
    "GIT_CONFIG_VALUE_0",
    "HARNESS_EXECUTOR",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "http_proxy",
    "https_proxy",
    "NO_PROXY",
    "no_proxy",
    "TMPDIR",
    "TMP",
    "TEMP",
    "GIT_CEILING_DIRECTORIES",
    "HARNESS_VERIFY_COLD",
    "CARGO_TARGET_DIR",
];
/// The egress sidecar listens here; its allowlist reaches it in this variable.
pub const PROXY_PORT: u16 = 3128;
pub const ALLOWED_HOSTS_ENV: &str = "HARNESS_EGRESS_ALLOWED_HOSTS";
pub const PROXY_URL_ENV_NAMES: [&str; 4] =
    ["HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"];
pub const PROXY_BYPASS_ENV_NAMES: [&str; 2] = ["NO_PROXY", "no_proxy"];
/// Loopback stays inside the worker's own container, so it never needs the proxy.
pub const PROXY_BYPASS: &str = "localhost,127.0.0.1,::1";

/// What a launch needs besides the plan: the labels, the adapter command, the pinned image ids,
/// the host user and the engine mode that `observe` found.
#[derive(Clone, Copy, Debug)]
pub struct Spec<'a> {
    pub plan: &'a Plan,
    pub labels: &'a Labels,
    pub command: &'a [String],
    pub worker_image_id: &'a str,
    pub proxy_image_id: Option<&'a str>,
    pub user: HostUser,
    pub mode: Mode,
    pub selinux: bool,
}

/// The name of a dispatch's worker container.
pub fn container_name(dispatch_id: &str) -> String {
    format!("harness-{dispatch_id}")
}

/// The name of a dispatch's egress-proxy sidecar, also its DNS name on the internal network.
pub fn proxy_name(dispatch_id: &str) -> String {
    format!("{}-proxy", container_name(dispatch_id))
}

/// The name of a dispatch's internal network.
pub fn network_name(dispatch_id: &str) -> String {
    format!("{}-net", container_name(dispatch_id))
}

/// The name base of the objects of attempt `attempt` of a dispatch's QA run: its network is
/// `<base>-net`, its sidecar `<base>-proxy` and the container of a command `<base>-<stage_id>`.
pub fn qa_base(dispatch_id: &str, attempt: i64) -> String {
    format!("{}-qa{attempt}", container_name(dispatch_id))
}

/// The sidecar of the objects named after `base`.
pub fn sidecar_name(base: &str) -> String {
    format!("{base}-proxy")
}

/// The internal network of the objects named after `base`.
pub fn internal_network_name(base: &str) -> String {
    format!("{base}-net")
}

/// The Podman sidecar's DNS-enabled external network, never attached to a worker.
pub fn egress_network_name(base: &str) -> String {
    format!("{base}-egress-net")
}

fn owned(parts: &[&str]) -> Vec<String> {
    parts.iter().map(|part| (*part).to_owned()).collect()
}

/// The `--label` options of every object an execution creates.
pub fn labels_argv(labels: &Labels) -> Vec<String> {
    [
        (LABEL_DISPATCH, &labels.dispatch),
        (LABEL_REPOSITORY, &labels.repository),
        (LABEL_PLAN_DIGEST, &labels.plan_digest),
        (LABEL_OPERATION, &labels.operation),
        (LABEL_EXECUTION, &labels.execution),
    ]
    .into_iter()
    .flat_map(|(key, value)| ["--label".to_owned(), format!("{key}={value}")])
    .collect()
}

/// Parents before the roots nested in them, so a nested mount is never hidden; then by path.
fn sort_mounts(mounts: &mut [(String, bool)]) {
    mounts.sort_by(|(a, _), (b, _)| {
        (Path::new(a).components().count(), a).cmp(&(Path::new(b).components().count(), b))
    });
}

/// One `--mount` bind per entry, read-only unless it is written.
fn push_mounts(argv: &mut Vec<String>, mounts: &[(String, bool)]) {
    for (path, write) in mounts {
        argv.push("--mount".to_owned());
        argv.push(format!(
            "type=bind,source={path},target={path}{}",
            if *write { "" } else { ",readonly" }
        ));
    }
}

/// One bind mount per plan root, read-write when any requirement writes it; parents come before
/// the roots nested in them, so a nested mount is never hidden.
pub fn mounts(requirements: &[Requirement]) -> Vec<(String, bool)> {
    let mut access: Vec<(String, bool)> = Vec::new();
    for item in requirements {
        match access.iter_mut().find(|(path, _)| *path == item.path) {
            Some((_, write)) => *write |= item.write,
            None => access.push((item.path.clone(), item.write)),
        }
    }
    sort_mounts(&mut access);
    access
}

/// What every worker-like container shares: the identity of a worker, no capabilities, no new
/// privileges, the tmpfs home and the fixed environment.
fn push_worker_common(
    argv: &mut Vec<String>,
    engine: Kind,
    mode: Mode,
    selinux: bool,
    user: HostUser,
) {
    argv.extend(identity_argv(engine, mode, selinux, user, true));
    argv.extend(owned(&[
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--tmpfs",
    ]));
    argv.push(format!("{CONTAINER_HOME}:rw,exec,nosuid,nodev,mode=1777"));
    for (name, value) in FIXED_ENV {
        argv.extend(["--env".to_owned(), format!("{name}={value}")]);
    }
}

/// The proxy URL of the sidecar named `proxy` and the loopback bypass.
fn push_proxy_env(argv: &mut Vec<String>, proxy: &str) {
    let url = format!("http://{proxy}:{PROXY_PORT}");
    for name in PROXY_URL_ENV_NAMES {
        argv.extend(["--env".to_owned(), format!("{name}={url}")]);
    }
    for name in PROXY_BYPASS_ENV_NAMES {
        argv.extend(["--env".to_owned(), format!("{name}={PROXY_BYPASS}")]);
    }
}

/// The options that keep host file ownership for the engine mode, then SELinux.
///
/// A rootful engine runs the host `uid:gid`. Rootless Podman keeps the host id with
/// `--userns=keep-id`. Rootless Docker maps container root to the host user, so the worker pins
/// `--user 0:0`; the sidecar keeps its own image user. SELinux gets `label=disable`.
pub fn identity_argv(
    engine: Kind,
    mode: Mode,
    selinux: bool,
    user: HostUser,
    worker: bool,
) -> Vec<String> {
    let mut argv = if mode != Mode::Rootless {
        vec!["--user".to_owned(), format!("{}:{}", user.uid, user.gid)]
    } else if engine == Kind::Podman {
        owned(&["--userns=keep-id"])
    } else if worker {
        owned(&["--user", "0:0"])
    } else {
        Vec::new()
    };
    if selinux {
        argv.extend(owned(&["--security-opt", "label=disable"]));
    }
    argv
}

/// The exact `<engine> create` of the approved worker: plan roots only, no direct network, and
/// every plan environment name as `--env NAME` without a value, and every cache variable as
/// `--env NAME=<pinned cache path>`.
///
/// # Errors
/// The plan has no `checkout` root or the spec has no command.
pub fn create_argv(spec: &Spec<'_>) -> Result<Vec<String>, String> {
    let plan = spec.plan;
    let dispatch = &spec.labels.dispatch;
    let checkout = plan
        .root("checkout")
        .ok_or("the plan has no checkout root to work in")?;
    let (program, args) = spec
        .command
        .split_first()
        .ok_or("the launch has no command to run")?;
    let hosts = !plan.hosts.is_empty();
    let engine = plan.engine;
    let mut argv = owned(&[engine.as_str(), "create", "--pull", "never", "--name"]);
    argv.push(container_name(dispatch));
    argv.push("--network".to_owned());
    argv.push(if hosts {
        network_name(dispatch)
    } else {
        "none".to_owned()
    });
    push_worker_common(&mut argv, engine, spec.mode, spec.selinux, spec.user);
    if hosts {
        push_proxy_env(&mut argv, &proxy_name(dispatch));
    }
    for name in &plan.environment {
        argv.extend(["--env".to_owned(), name.clone()]);
    }
    for (name, path) in plan.cache_variables() {
        argv.extend(["--env".to_owned(), format!("{name}={path}")]);
    }
    argv.extend(labels_argv(spec.labels));
    argv.push("--workdir".to_owned());
    argv.push(checkout.to_owned());
    push_mounts(&mut argv, &mounts(&plan.requirements));
    // The image is the pinned id, never the tag: a retag after approval cannot change it.
    argv.extend(["--entrypoint".to_owned(), program.clone()]);
    argv.push(spec.worker_image_id.to_owned());
    argv.extend(args.iter().cloned());
    Ok(argv)
}

/// The `<engine> network create` of the internal network of the objects named after `base`: no
/// route out of it.
pub fn network_argv(spec: &Spec<'_>, base: &str) -> Vec<String> {
    let mut argv = owned(&[spec.plan.engine.as_str(), "network", "create", "--internal"]);
    argv.extend(labels_argv(spec.labels));
    argv.push(internal_network_name(base));
    argv
}

/// A dedicated external bridge: Podman's default network has no DNS forwarding.
pub fn egress_network_argv(spec: &Spec<'_>, base: &str) -> Vec<String> {
    let mut argv = owned(&[spec.plan.engine.as_str(), "network", "create"]);
    argv.extend(labels_argv(spec.labels));
    argv.push(egress_network_name(base));
    argv
}

/// The `<engine> create` of the egress sidecar of the objects named after `base` from its pinned
/// id, on their internal network.
///
/// # Errors
/// The spec has no pinned sidecar image id.
pub fn proxy_argv(
    spec: &Spec<'_>,
    base: &str,
    upstream: &[(String, Ipv4Addr)],
) -> Result<Vec<String>, String> {
    let image = spec
        .proxy_image_id
        .ok_or("the plan has hosts but no pinned proxy image")?;
    let engine = spec.plan.engine;
    let mut argv = owned(&[engine.as_str(), "create", "--pull", "never", "--name"]);
    argv.push(sidecar_name(base));
    argv.push("--network".to_owned());
    argv.push(internal_network_name(base));
    argv.extend(identity_argv(
        engine,
        spec.mode,
        spec.selinux,
        spec.user,
        false,
    ));
    argv.extend(owned(&[
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--read-only",
        "--env",
    ]));
    argv.push(format!("{ALLOWED_HOSTS_ENV}={}", spec.plan.hosts.join(",")));
    // The runtime's own upstream proxy reaches the sidecar only, by name: the engine CLI copies
    // each value from its environment (or omits an unset one), so no proxy credential enters the
    // argv, a log or the ledger (#1201).
    for name in PROXY_URL_ENV_NAMES.iter().chain(&PROXY_BYPASS_ENV_NAMES) {
        argv.extend(["--env".to_owned(), (*name).to_owned()]);
    }
    // The upstream proxy's name is resolved on the host and pinned in the sidecar's own hosts
    // file: the container DNS may not know corporate names, and no other container learns them.
    for (host, address) in upstream {
        argv.extend(["--add-host".to_owned(), format!("{host}:{address}")]);
    }
    argv.extend(labels_argv(spec.labels));
    argv.push(image.to_owned());
    Ok(argv)
}

/// The host and port of an upstream proxy URL that need a name lookup: `None` for an empty or
/// unparsable value and for an address literal, which the sidecar reaches without DNS.
pub fn upstream_proxy_host(url: &str) -> Option<(String, u16)> {
    let url = url.trim();
    let (scheme, rest) = url.split_once("://").unwrap_or(("http", url));
    let authority = rest.split(['/', '?', '#']).next().unwrap_or_default();
    let authority = authority
        .rsplit_once('@')
        .map_or(authority, |(_, host)| host);
    if authority.starts_with('[') {
        return None;
    }
    let (host, port) = match authority.rsplit_once(':') {
        Some((host, port)) => (host, port.parse().ok()?),
        None => (
            authority,
            if scheme.eq_ignore_ascii_case("https") {
                443
            } else {
                80
            },
        ),
    };
    let valid = host
        .chars()
        .all(|c| c.is_ascii_alphanumeric() || c == '-' || c == '.');
    if host.is_empty() || !valid || host.parse::<IpAddr>().is_ok() {
        return None;
    }
    Some((host.to_ascii_lowercase(), port))
}

/// What runs one QA command: its words, given to `/bin/sh -c` for a command text.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum QaCommand {
    /// An approved command text, run verbatim by `/bin/sh -c`.
    Shell(String),
    /// An approved argv: its first word is the entrypoint.
    Argv(Vec<String>),
}

/// What every command of one QA run shares: the engine, the name base of its objects, whether
/// its sidecar exists, the plan's environment names, the settings the runtime sets itself, the
/// labels, the clean checkout, the narrowed mounts and the pinned image id.
#[derive(Clone, Copy, Debug)]
pub struct QaRun<'a> {
    pub engine: Kind,
    pub base: &'a str,
    pub hosts: bool,
    pub environment: &'a [String],
    pub settings: &'a [(String, String)],
    pub labels: &'a Labels,
    pub workdir: &'a str,
    pub mounts: &'a [(String, bool)],
    pub image_id: &'a str,
    pub user: HostUser,
    pub mode: Mode,
    pub selinux: bool,
}

/// The exact foreground `<engine> run --rm --init` of one QA command: the worker's identity,
/// capabilities, home, environment and labels, the run's own network and mounts, and the pinned
/// image id; never detached, privileged, restarted or given a volume.
///
/// # Errors
/// An argv command without words.
pub fn qa_run_argv(
    run: &QaRun<'_>,
    stage_id: &str,
    command: &QaCommand,
) -> Result<Vec<String>, String> {
    let (entrypoint, args) = match command {
        QaCommand::Shell(text) => ("/bin/sh".to_owned(), vec!["-c".to_owned(), text.clone()]),
        QaCommand::Argv(words) => words
            .split_first()
            .map(|(first, rest)| (first.clone(), rest.to_vec()))
            .ok_or("the QA command has no words to run")?,
    };
    let mut argv = owned(&[
        run.engine.as_str(),
        "run",
        "--rm",
        "--init",
        "--pull",
        "never",
        "--name",
    ]);
    argv.push(format!("{}-{stage_id}", run.base));
    argv.push("--network".to_owned());
    argv.push(if run.hosts {
        internal_network_name(run.base)
    } else {
        "none".to_owned()
    });
    push_worker_common(&mut argv, run.engine, run.mode, run.selinux, run.user);
    if run.hosts {
        push_proxy_env(&mut argv, &sidecar_name(run.base));
    }
    // A name the run sets itself keeps the run's value, never the host's.
    for name in run
        .environment
        .iter()
        .filter(|name| !run.settings.iter().any(|(set, _)| set == *name))
    {
        argv.extend(["--env".to_owned(), name.clone()]);
    }
    for (name, value) in run.settings {
        argv.extend(["--env".to_owned(), format!("{name}={value}")]);
    }
    argv.extend(labels_argv(run.labels));
    argv.push("--workdir".to_owned());
    argv.push(run.workdir.to_owned());
    let mut mounts = run.mounts.to_vec();
    sort_mounts(&mut mounts);
    push_mounts(&mut argv, &mounts);
    argv.extend(["--entrypoint".to_owned(), entrypoint]);
    argv.push(run.image_id.to_owned());
    argv.extend(args);
    Ok(argv)
}
