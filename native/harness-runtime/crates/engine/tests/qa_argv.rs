//! The QA run of ADR 0022 and 0023 at the engine boundary: the exact foreground `run --rm --init`
//! of one QA command, the run-wide sidecar and network stage, the QA object names in the object
//! listing, and the attached runs of the scripted engine.

use std::fs::File;
use std::mem::DropGuard;
use std::path::PathBuf;
use std::time::Duration;

use engine::argv::{self, QaCommand, QaRun, Spec};
use engine::facts::Mode;
use engine::ops::{self, ObjectKind};
use engine::plan::{HostUser, Labels, Plan};
use engine::{Answer, Attached, Engine, Kind, Run, Scripted};
use serde_json::json;

const PIN: &str = "sha256:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa";
const ID: &str = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";
const NET: &str = "89abcdef0123456789abcdef0123456789abcdef0123456789abcdef01234567";

fn labels() -> Labels {
    Labels {
        dispatch: "d1".to_owned(),
        repository: "/work/repo/.git".to_owned(),
        plan_digest: "digest".to_owned(),
        operation: "qa-op".to_owned(),
        execution: "qa-op".to_owned(),
    }
}

fn strings(parts: &[&str]) -> Vec<String> {
    parts.iter().map(|part| (*part).to_owned()).collect()
}

fn run<'a>(
    labels: &'a Labels,
    hosts: bool,
    environment: &'a [String],
    settings: &'a [(String, String)],
    mounts: &'a [(String, bool)],
) -> QaRun<'a> {
    QaRun {
        engine: Kind::Podman,
        base: "harness-d1-qa2",
        hosts,
        environment,
        settings,
        labels,
        workdir: "/work/runs/qa/run-1/checkout",
        mounts,
        image_id: PIN,
        user: HostUser {
            uid: 1000,
            gid: 1000,
        },
        mode: Mode::Rootless,
        selinux: true,
    }
}

#[test]
fn a_shell_command_runs_in_a_foreground_rm_init_container_from_the_pinned_id() {
    let labels = labels();
    let environment = strings(&["PIP_INDEX_URL"]);
    let settings = vec![("TMPDIR".to_owned(), "/work/runs/qa/run-1/tmp".to_owned())];
    let mounts = vec![
        ("/work/repo/.git".to_owned(), false),
        ("/work/runs".to_owned(), true),
    ];
    let qa = run(&labels, false, &environment, &settings, &mounts);

    let argv =
        argv::qa_run_argv(&qa, "gate-1", &QaCommand::Shell("make lint".to_owned())).expect("argv");

    let mut expected = strings(&[
        "podman",
        "run",
        "--rm",
        "--init",
        "--pull",
        "never",
        "--name",
        "harness-d1-qa2-gate-1",
        "--network",
        "none",
        "--userns=keep-id",
        "--security-opt",
        "label=disable",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--tmpfs",
        "/harness-home:rw,exec,nosuid,nodev,mode=1777",
        "--env",
        "HOME=/harness-home",
        "--env",
        "GIT_CONFIG_COUNT=1",
        "--env",
        "GIT_CONFIG_KEY_0=safe.directory",
        "--env",
        "GIT_CONFIG_VALUE_0=*",
        "--env",
        "HARNESS_EXECUTOR=docker",
        "--env",
        "PIP_INDEX_URL",
        "--env",
        "TMPDIR=/work/runs/qa/run-1/tmp",
        "--label",
        "harness.dispatch=d1",
        "--label",
        "harness.repository=/work/repo/.git",
        "--label",
        "harness.plan_digest=digest",
        "--label",
        "harness.operation=qa-op",
        "--label",
        "harness.execution=qa-op",
        "--workdir",
        "/work/runs/qa/run-1/checkout",
        "--mount",
        "type=bind,source=/work/runs,target=/work/runs",
        "--mount",
        "type=bind,source=/work/repo/.git,target=/work/repo/.git,readonly",
        "--entrypoint",
        "/bin/sh",
    ]);
    expected.extend(strings(&[PIN, "-c", "make lint"]));
    assert_eq!(argv, expected);
    for forbidden in ["--privileged", "volume", "-d", "--detach", "--restart"] {
        assert!(!argv.iter().any(|part| part == forbidden), "{forbidden}");
    }
    assert!(!argv.iter().any(|part| part.contains(".sock")));
}

#[test]
fn an_argv_command_keeps_its_words_and_hosts_route_through_the_run_sidecar() {
    let labels = labels();
    let qa = run(&labels, true, &[], &[], &[]);

    let argv = argv::qa_run_argv(
        &qa,
        "probe-1",
        &QaCommand::Argv(strings(&["python3", "-c", "print(1)"])),
    )
    .expect("argv");

    let at = |flag: &str| argv.iter().position(|part| part == flag).expect(flag);
    assert_eq!(argv[at("--network") + 1], "harness-d1-qa2-net");
    assert!(argv.contains(&"HTTPS_PROXY=http://harness-d1-qa2-proxy:3128".to_owned()));
    assert!(argv.contains(&"NO_PROXY=localhost,127.0.0.1,::1".to_owned()));
    assert_eq!(
        argv[at("--entrypoint")..],
        strings(&["--entrypoint", "python3", PIN, "-c", "print(1)"])
    );
    assert_eq!(argv::qa_base("d1", 2), "harness-d1-qa2");
}

/// The runtime's own upstream proxy settings, passed by name only to the egress sidecar (#1201).
const UPSTREAM_PROXY_NAMES: [&str; 6] = [
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "http_proxy",
    "https_proxy",
    "NO_PROXY",
    "no_proxy",
];

/// The `--env NAME` words without `=`: the engine copies their values from its own environment.
fn value_less_proxy_names(argv: &[String]) -> Vec<&str> {
    argv.windows(2)
        .filter(|pair| pair[0] == "--env" && UPSTREAM_PROXY_NAMES.contains(&pair[1].as_str()))
        .map(|pair| pair[1].as_str())
        .collect()
}

#[test]
fn the_upstream_proxy_names_reach_the_sidecar_only_and_never_with_a_value() {
    let plan = plan(&["pypi.org"]);
    let labels = labels();
    let adapter = strings(&["/adapter"]);
    let spec = Spec {
        command: &adapter,
        ..spec(&plan, &labels)
    };
    let qa = run(&labels, true, &[], &[], &[]);

    let sidecar = argv::proxy_argv(&spec, "harness-d1-qa2", &[]).expect("sidecar");
    let worker = argv::create_argv(&spec).expect("worker");
    let command = argv::qa_run_argv(&qa, "probe-1", &QaCommand::Shell("make lint".to_owned()))
        .expect("command");

    assert_eq!(value_less_proxy_names(&sidecar), UPSTREAM_PROXY_NAMES);
    assert!(
        sidecar
            .iter()
            .all(|part| !part.contains("PROXY=") && !part.contains("proxy="))
    );
    assert!(value_less_proxy_names(&worker).is_empty(), "{worker:?}");
    assert!(value_less_proxy_names(&command).is_empty(), "{command:?}");
}

fn plan(hosts: &[&str]) -> Plan {
    Plan::parse(&json!({
        "container": {"engine": "podman", "worker_image": "w:1", "proxy_image": "p:1"},
        "network": {"hosts": hosts},
        "requirements": [{"resource": "checkout", "path": "/work/repo", "access": "read"}],
        "plan_digest": "digest",
    }))
    .expect("plan")
}

fn spec<'a>(plan: &'a Plan, labels: &'a Labels) -> Spec<'a> {
    Spec {
        plan,
        labels,
        command: &[],
        worker_image_id: PIN,
        proxy_image_id: Some("sha256:p"),
        user: HostUser { uid: 1, gid: 1 },
        mode: Mode::Rootless,
        selinux: false,
    }
}

#[test]
fn the_podman_sidecar_has_dns_egress_separate_from_the_internal_network() {
    let plan = plan(&["pypi.org"]);
    let labels = labels();
    let engine = Scripted::new(Kind::Podman);
    engine
        .answer(&["podman", "network"], Answer::success(NET))
        .answer(&["podman", "create"], Answer::success(ID))
        .answer(&["podman", "start"], Answer::success(""));

    let sidecar = ops::sidecar(&engine, &spec(&plan, &labels), "harness-d1-qa2").expect("sidecar");

    assert_eq!(sidecar.proxy_id.as_deref(), Some(ID));
    assert_eq!(
        sidecar.objects,
        vec![
            (ObjectKind::Network, "harness-d1-qa2-net".to_owned()),
            (ObjectKind::Network, "harness-d1-qa2-egress-net".to_owned()),
            (ObjectKind::Container, "harness-d1-qa2-proxy".to_owned()),
        ]
    );
    let calls = engine.calls();
    assert_eq!(calls.len(), 5, "{calls:?}");
    assert_eq!(
        calls[0][..4],
        strings(&["podman", "network", "create", "--internal"])
    );
    assert_eq!(
        calls[0].last().map(String::as_str),
        Some("harness-d1-qa2-net")
    );
    assert_eq!(calls[1][..3], strings(&["podman", "network", "create"]));
    assert!(!calls[1].contains(&"--internal".to_owned()));
    assert_eq!(
        calls[1].last().map(String::as_str),
        Some("harness-d1-qa2-egress-net")
    );
    assert_eq!(
        calls[2][..6],
        strings(&[
            "podman",
            "create",
            "--pull",
            "never",
            "--name",
            "harness-d1-qa2-proxy"
        ])
    );
    assert!(calls[2].contains(&"HARNESS_EGRESS_ALLOWED_HOSTS=pypi.org".to_owned()));
    assert_eq!(value_less_proxy_names(&calls[2]), UPSTREAM_PROXY_NAMES);
    assert_eq!(
        calls[3],
        strings(&[
            "podman",
            "network",
            "connect",
            "harness-d1-qa2-egress-net",
            ID
        ])
    );
    assert_eq!(calls[4], strings(&["podman", "start", ID]));
}

#[test]
fn an_offline_run_has_no_sidecar_and_a_failed_sidecar_is_rolled_back() {
    let labels = labels();
    let offline = plan(&[]);
    let engine = Scripted::new(Kind::Podman);

    let sidecar = ops::sidecar(&engine, &spec(&offline, &labels), "harness-d1-qa2").expect("none");

    assert_eq!(sidecar.proxy_id, None);
    assert!(sidecar.objects.is_empty());
    assert!(engine.calls().is_empty());

    let online = plan(&["pypi.org"]);
    engine
        .answer(&["podman", "network"], Answer::success(NET))
        .answer(&["podman", "create"], Answer::success(ID))
        .answer(&["podman", "start"], Answer::failure("cannot start"))
        .answer(&["podman", "rm"], Answer::success(""));
    let failure =
        ops::sidecar(&engine, &spec(&online, &labels), "harness-d1-qa2").expect_err("start fails");
    assert_eq!(failure.removals.len(), 3);
    let calls = engine.calls();
    assert_eq!(
        calls[calls.len() - 3..],
        [
            strings(&["podman", "rm", "--force", "harness-d1-qa2-proxy"]),
            strings(&["podman", "network", "rm", "harness-d1-qa2-egress-net"]),
            strings(&["podman", "network", "rm", "harness-d1-qa2-net"]),
        ]
    );
}

#[test]
fn the_object_listing_names_the_roles_of_a_qa_run() {
    let engine = Scripted::new(Kind::Podman);
    let repo = "/work/repo/.git";
    let item = |id: &str, name: &str| {
        json!({"Id": id, "Name": format!("/{name}"), "State": {"Status": "running"},
               "Config": {"Labels": {"harness.dispatch": "d1", "harness.repository": repo,
                                     "harness.execution": "qa-op"}}})
    };
    engine
        .answer(&["podman", "ps"], Answer::success(format!("{ID}\n{NET}")))
        .answer(&["podman", "network", "ls"], Answer::success("n1\nn2"))
        .answer(
            &["podman", "container", "inspect"],
            Answer::success(
                json!([
                    item(ID, "harness-d1-qa2-gate-1"),
                    item(NET, "harness-d1-qa2-proxy")
                ])
                .to_string(),
            ),
        )
        .answer(
            &["podman", "network", "inspect"],
            Answer::success(
                json!([{"id": "n1", "name": "harness-d1-qa2-net",
                        "labels": {"harness.dispatch": "d1", "harness.repository": repo,
                                   "harness.execution": "qa-op"}},
                       {"id": "n2", "name": "harness-d1-qa2-egress-net",
                        "labels": {"harness.dispatch": "d1", "harness.repository": repo,
                                   "harness.execution": "qa-op"}}])
                .to_string(),
            ),
        );

    let found = ops::objects(&engine, repo, Some("d1")).expect("objects");

    let roles: Vec<(&str, &str)> = found
        .iter()
        .map(|object| (object.name.as_str(), object.role.as_str()))
        .collect();
    assert_eq!(
        roles,
        [
            ("harness-d1-qa2-gate-1", "worker"),
            ("harness-d1-qa2-proxy", "proxy"),
            ("harness-d1-qa2-net", "network"),
            ("harness-d1-qa2-egress-net", "network"),
        ]
    );
}

/// A scratch directory removed when the guard drops, even when the test panics.
type TempDir = DropGuard<PathBuf, fn(PathBuf)>;

fn remove_dir(dir: PathBuf) {
    let _ = std::fs::remove_dir_all(dir);
}

fn streams(name: &str) -> (TempDir, File, File) {
    let dir = std::env::temp_dir().join(format!("engine-attached-{name}-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    std::fs::create_dir_all(&dir).expect("dir");
    let out = File::create(dir.join("out")).expect("out");
    let err = File::create(dir.join("err")).expect("err");
    (DropGuard::new(dir, remove_dir), out, err)
}

fn wait(run: &mut Box<dyn Attached>) -> Option<i32> {
    for _ in 0..200 {
        if let Some(exit) = run.try_wait().expect("wait") {
            return exit.code;
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    panic!("the attached run did not end");
}

#[test]
fn a_scripted_attached_run_writes_both_streams_and_ends_with_its_code() {
    let engine = Scripted::new(Kind::Podman);
    engine.attach(
        &[
            "podman",
            "run",
            "--rm",
            "--init",
            "--pull",
            "never",
            "--name",
            "harness-d1-qa2-gate-1",
        ],
        Run::finish("out\n", "err\n", 3),
    );
    let (dir, out, err) = streams("finish");

    let mut attached = engine
        .spawn(
            &strings(&[
                "podman",
                "run",
                "--rm",
                "--init",
                "--pull",
                "never",
                "--name",
                "harness-d1-qa2-gate-1",
            ]),
            out,
            err,
        )
        .expect("spawn");

    assert_eq!(wait(&mut attached), Some(3));
    assert_eq!(
        std::fs::read_to_string(dir.join("out")).expect("out"),
        "out\n"
    );
    assert_eq!(
        std::fs::read_to_string(dir.join("err")).expect("err"),
        "err\n"
    );
    let (_, out, err) = streams("unscripted");
    assert!(
        engine
            .spawn(&strings(&["podman", "run", "x"]), out, err)
            .is_err()
    );
}

#[test]
fn a_hanging_scripted_run_ends_only_when_its_container_is_stopped_or_killed() {
    let engine = Scripted::new(Kind::Podman);
    engine
        .attach(&["podman", "run"], Run::until_stopped("partial\n", ""))
        .answer(&["podman", "stop"], Answer::success(""))
        .answer(&["podman", "kill"], Answer::success(""));
    let argv = |name: &str| strings(&["podman", "run", "--rm", "--name", name]);

    let (dir, out, err) = streams("hang");
    let mut stopped = engine
        .spawn(&argv("harness-d1-qa2-a"), out, err)
        .expect("spawn");
    let (_, out, err) = streams("hang-kill");
    let mut killed = engine
        .spawn(&argv("harness-d1-qa2-b"), out, err)
        .expect("spawn");
    let (_, out, err) = streams("hang-cli");
    let mut cli = engine
        .spawn(&argv("harness-d1-qa2-c"), out, err)
        .expect("spawn");

    assert_eq!(stopped.try_wait().expect("wait"), None);
    assert!(ops::stop(&engine, "harness-d1-qa2-a", Duration::from_secs(1)).0);
    assert!(ops::kill(&engine, "harness-d1-qa2-b").0);
    cli.kill();

    assert_eq!(wait(&mut stopped), Some(143));
    assert_eq!(wait(&mut killed), Some(137));
    assert_eq!(wait(&mut cli), None, "a killed CLI has no exit code");
    assert_eq!(
        std::fs::read_to_string(dir.join("out")).expect("out"),
        "partial\n"
    );
}

#[test]
fn the_cli_engine_attaches_only_its_own_binary() {
    let (dir, out, err) = streams("cli");
    let refused = engine::Cli(Kind::Docker).spawn(&strings(&["podman", "run"]), out, err);
    assert!(refused.is_err());
    drop(dir);
}

fn cache_plan(variable: &serde_json::Value, resource: &str) -> Result<Plan, String> {
    Plan::parse(&json!({
        "container": {"engine": "docker", "worker_image": "w:1"},
        "network": {"hosts": []},
        "requirements": [
            {"resource": "checkout", "path": "/work/repo", "access": "read"},
            {"resource": resource, "path": "/work/cache/cargo", "access": "write",
             "variable": variable},
        ],
        "plan_digest": "digest",
    }))
}

#[test]
fn a_cache_variable_names_its_pinned_path_and_takes_no_runtime_name() {
    let plan = cache_plan(&json!("CARGO_HOME"), "cache").expect("plan");
    assert_eq!(
        plan.cache_variables(),
        vec![("CARGO_HOME".to_owned(), "/work/cache/cargo".to_owned())]
    );
    let without = plan_without_variable();
    assert!(without.cache_variables().is_empty());
    for (variable, resource) in [
        (json!("SRC"), "checkout"),
        (json!("A=B"), "cache"),
        (json!(""), "cache"),
        (json!(7), "cache"),
        (json!("HOME"), "cache"),
        (json!("TMPDIR"), "cache"),
        (json!("CARGO_TARGET_DIR"), "cache"),
        (json!("HTTPS_PROXY"), "cache"),
    ] {
        assert!(
            cache_plan(&variable, resource).is_err(),
            "{variable} on {resource} is accepted"
        );
    }
}

fn plan_without_variable() -> Plan {
    Plan::parse(&json!({
        "container": {"engine": "docker", "worker_image": "w:1"},
        "requirements": [
            {"resource": "cache", "path": "/work/cache/pip", "access": "write"},
        ],
        "plan_digest": "digest",
    }))
    .expect("plan")
}

#[test]
fn a_qa_command_gets_the_cache_path_and_a_run_scoped_target_dir_without_a_volume() {
    let labels = labels();
    // A plan name the run sets itself never reaches the container as a bare host value.
    let environment = strings(&["CARGO_TARGET_DIR", "PIP_INDEX_URL"]);
    let settings = vec![
        ("TMPDIR".to_owned(), "/work/runs/qa/run-1/tmp".to_owned()),
        (
            "CARGO_TARGET_DIR".to_owned(),
            "/work/runs/qa/run-1/cargo-target".to_owned(),
        ),
        ("CARGO_HOME".to_owned(), "/work/cache/cargo".to_owned()),
    ];
    let mounts = vec![
        ("/work/runs/qa/run-1".to_owned(), true),
        ("/work/cache/cargo".to_owned(), true),
    ];
    let mut qa = run(&labels, false, &environment, &settings, &mounts);
    qa.engine = Kind::Docker;
    qa.mode = Mode::Rootful;

    let argv = argv::qa_run_argv(&qa, "cargo-1", &QaCommand::Shell("cargo test".to_owned()))
        .expect("argv");

    let joined = argv.join(" ");
    for part in [
        "run --rm --init",
        "--user 1000:1000",
        "--tmpfs /harness-home:rw,exec,nosuid,nodev,mode=1777",
        "--env CARGO_HOME=/work/cache/cargo",
        "--env CARGO_TARGET_DIR=/work/runs/qa/run-1/cargo-target",
        "--env PIP_INDEX_URL",
        "type=bind,source=/work/cache/cargo,target=/work/cache/cargo",
    ] {
        assert!(joined.contains(part), "{part} not in {joined}");
    }
    assert!(
        !argv.iter().any(|part| part == "CARGO_TARGET_DIR"),
        "{joined}"
    );
    for forbidden in [
        "--volume",
        "-v",
        "type=volume",
        "--detach",
        "-d",
        "--restart",
    ] {
        assert!(
            !argv
                .iter()
                .any(|part| part == forbidden || part.starts_with("type=volume")),
            "{forbidden} in {joined}"
        );
    }
}

#[test]
fn the_upstream_proxy_name_is_pinned_in_the_sidecar_hosts_only() {
    let plan = plan(&["pypi.org"]);
    let labels = labels();
    let adapter = strings(&["/adapter"]);
    let spec = Spec {
        command: &adapter,
        ..spec(&plan, &labels)
    };
    let upstream = [(
        "proxy.corp.example".to_owned(),
        std::net::Ipv4Addr::new(10, 1, 2, 3),
    )];

    let sidecar = argv::proxy_argv(&spec, "harness-d1-qa2", &upstream).expect("sidecar");
    let worker = argv::create_argv(&spec).expect("worker");

    let at = sidecar
        .iter()
        .position(|part| part == "--add-host")
        .expect("add-host");
    assert_eq!(sidecar[at + 1], "proxy.corp.example:10.1.2.3");
    assert_eq!(sidecar.last().map(String::as_str), Some("sha256:p"));
    assert!(
        !worker.iter().any(|part| part == "--add-host"),
        "{worker:?}"
    );
    assert!(
        !argv::proxy_argv(&spec, "harness-d1-qa2", &[])
            .expect("sidecar")
            .iter()
            .any(|part| part == "--add-host")
    );
}

/// The `--add-host` values of one sidecar create.
fn added_hosts(argv: &[String]) -> Vec<String> {
    argv.windows(2)
        .filter(|pair| pair[0] == "--add-host")
        .map(|pair| pair[1].clone())
        .collect()
}

#[test]
fn the_sidecar_pins_the_upstream_proxies_of_its_engine_only() {
    let plan = plan(&["pypi.org"]);
    let labels = labels();
    let script = |engine: &Scripted| {
        engine
            .answer(&["podman", "network"], Answer::success(NET))
            .answer(&["podman", "create"], Answer::success(ID))
            .answer(&["podman", "start"], Answer::success(""));
    };
    let pinned = Scripted::new(Kind::Podman);
    script(&pinned);
    pinned.upstream(&[("proxy.corp.example", std::net::Ipv4Addr::new(10, 1, 2, 3))]);
    let plain = Scripted::new(Kind::Podman);
    script(&plain);

    ops::sidecar(&pinned, &spec(&plan, &labels), "harness-d1-qa2").expect("sidecar");
    ops::sidecar(&plain, &spec(&plan, &labels), "harness-d1-qa2").expect("sidecar");

    assert_eq!(
        added_hosts(&pinned.calls()[2]),
        strings(&["proxy.corp.example:10.1.2.3"])
    );
    // A scripted engine has no upstream proxy unless the test sets one, whatever proxy the
    // test process itself runs behind.
    assert_eq!(added_hosts(&plain.calls()[2]), Vec::<String>::new());
}

#[test]
fn an_upstream_proxy_url_yields_the_name_to_resolve_without_credentials() {
    let host = |url: &str| argv::upstream_proxy_host(url);
    assert_eq!(
        host("http://Proxy.Corp.example:3128"),
        Some(("proxy.corp.example".to_owned(), 3128))
    );
    assert_eq!(
        host("http://user:secret@proxy.corp.example:8080/"),
        Some(("proxy.corp.example".to_owned(), 8080))
    );
    assert_eq!(
        host("proxy.corp.example:3128"),
        Some(("proxy.corp.example".to_owned(), 3128))
    );
    assert_eq!(
        host("https://proxy.corp.example"),
        Some(("proxy.corp.example".to_owned(), 443))
    );
    assert_eq!(
        host("http://proxy.corp.example"),
        Some(("proxy.corp.example".to_owned(), 80))
    );
    assert_eq!(host("http://10.0.0.5:3128"), None);
    assert_eq!(host("http://[fd00::5]:3128"), None);
    assert_eq!(host(""), None);
    assert_eq!(host("http://proxy:notaport"), None);
    assert_eq!(host("http://bad name:3128"), None);
}

#[test]
fn a_missing_value_is_refused_instead_of_an_empty_word() {
    let plan = plan(&["pypi.org"]);
    let labels = labels();
    let command = strings(&["/adapter"]);
    let full = Spec {
        command: &command,
        ..spec(&plan, &labels)
    };
    assert!(argv::create_argv(&full).is_ok());
    assert!(
        argv::create_argv(&Spec {
            command: &[],
            ..full
        })
        .is_err(),
        "no command"
    );
    let no_checkout = Plan::parse(&json!({
        "container": {"engine": "podman", "worker_image": "w:1"},
        "requirements": [{"resource": "cache", "path": "/work/cache", "access": "write"}],
        "plan_digest": "digest",
    }))
    .expect("plan");
    assert!(
        argv::create_argv(&Spec {
            plan: &no_checkout,
            ..full
        })
        .is_err(),
        "no checkout root"
    );
    assert!(argv::proxy_argv(&full, "harness-d1-qa2", &[]).is_ok());
    assert!(
        argv::proxy_argv(
            &Spec {
                proxy_image_id: None,
                ..full
            },
            "harness-d1-qa2",
            &[]
        )
        .is_err(),
        "no proxy image"
    );
    let qa = run(&labels, false, &[], &[], &[]);
    assert!(argv::qa_run_argv(&qa, "gate-1", &QaCommand::Argv(Vec::new())).is_err());
}

#[test]
fn a_launch_without_a_command_creates_nothing_it_does_not_remove() {
    let plan = plan(&["pypi.org"]);
    let labels = labels();
    let engine = Scripted::new(Kind::Podman);
    engine
        .answer(&["podman", "network"], Answer::success(NET))
        .answer(&["podman", "create"], Answer::success(ID))
        .answer(&["podman", "start"], Answer::success(""))
        .answer(&["podman", "rm"], Answer::success(""));

    let failure = ops::launch(&engine, &spec(&plan, &labels)).expect_err("no command");

    assert_eq!(failure.stage, "podman create");
    assert!(failure.detail.contains("command"), "{failure:?}");
    assert_eq!(failure.removals.len(), 3, "{failure:?}");
    assert!(
        !engine
            .calls()
            .iter()
            .any(|argv| argv.iter().any(|part| part == "harness-d1") && argv[1] == "create"),
        "the worker create never ran"
    );
}
