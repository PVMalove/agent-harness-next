# Container executor setup

This guide sets up the optional built-in container executor of `backend-orchestration`:
`extensions.runtime_access: "docker"`. With it, `harness-runtime` starts every approved external
dispatch in its own container, and `qa run` runs every QA gate command in its own container. The
executor applies only the access plan that the dispatch approval pinned. It never widens that plan,
never approves anything for a human and never enables auto-approve in an agent.

The harness never builds, pulls, pushes or publishes a container image. You build the images with
the commands in this guide, and the harness only runs the image ids that `dispatch propose` pinned.

## Verified and unverified environments

Real smokes in CI cover two environments: rootful Docker on a Linux GitHub Actions runner
(job `docker-smoke`), and rootless Podman on Fedora with SELinux enforcing and cgroup v2.
The Podman host delegates cpu, memory and pids to the user. Both smokes drive the public
coordinator commands with a real Git worktree, a real runtime store and real containers. They check these results:

- A worker dispatch (`dispatch propose`, `dispatch create`, `dispatch send`) runs its adapter in a
  container, and the files the worker writes belong to the host user.
- The worker reaches an allowed host through the egress proxy over HTTPS and HTTP.
- The proxy answers `403` for a host outside the allowlist, and the worker has no direct egress.
- A container QA run (`qa run`) records the real exit code of a failing gate command in the stage
  evidence and in the `failed` report.
- No container or network with the dispatch label remains after the worker or the QA run ends.

These environments are not verified by a real smoke. Only the engine argv matrix and a scripted
engine check them, so treat them as unverified on a live engine:

- Rootful Podman.
- Rootless Docker.
- Docker on a host with SELinux enforcing.

These environments are not supported. `dispatch preflight` reports each one as a blocker:

- Remote Podman.
- Docker with user namespace remapping (`userns-remap`).
- An engine CLI whose `info` answer does not match the selected engine, such as a
  Docker-compatible shim.
- Any platform other than Linux, and a repository that still uses the file ledger.

## Prerequisites

- A Linux host with a local Docker or Podman engine. The `docker` or `podman` CLI must be on the
  `PATH` of `harness-runtime serve`, and the user who runs it must be allowed to use the engine.
- The runtime store epoch. Cut the ledger over once with `harness-runtime migrate --repo <repo>`,
  then keep `harness-runtime serve --repo <repo>` running while you work.
- A transport of `external` in `assignment_plans` for every role that `access_policy.defaults` or
  its own `access_policy.roles.<role>` names: the executor wraps the command of an external
  adapter. Config load names such an `in-process` role in a warning, and `dispatch preflight`
  blocks it. A role that neither names keeps its legacy in-process launch (see
  [Container QA with in-process roles](#container-qa-with-in-process-roles)).
- The worker image, and the proxy image when `network.hosts` is not empty, present in the engine
  under the tags that the configuration names.
- An agent adapter that can run inside the worker image: the shipped `claude_worker.py` (see
  [Agent adapter in a container](#agent-adapter-in-a-container)) or a project-owned one.
- A C linker (`cc`) in the QA environment when the gate builds Rust with `cargo`, and a runtime
  socket path of at most 100 bytes: set a short absolute `XDG_RUNTIME_DIR` (or `TMPDIR`). Without
  either, the gate stops as `qa-environment-failure` instead of a developer retry. `harness health`
  warns before QA starts: `environment.c_linker` checks for `cc`, and
  `environment.runtime_socket_path` checks the runtime's own socket under `XDG_RUNTIME_DIR` or
  `/tmp/harness-<uid>`. The runtime ignores `TMPDIR`; test sockets under `TMPDIR` are not checked.
  `environment.qa_executables` warns when the executable of a `qa_gate_commands` entry is not
  found. These checks only read the environment of the process that runs `harness health`.

## Configuration and overrides

Select the executor in `.harness/orchestration.json` and name the images in `access_policy`:

```json
{
  "extensions": {"runtime_access": "docker"},
  "access_policy": {
    "defaults": {
      "mode": "sandbox",
      "container": {
        "engine": "docker",
        "worker_image": "harness-worker:local",
        "proxy_image": "harness-proxy:local"
      },
      "environment": ["ANTHROPIC_API_KEY"],
      "network": {"hosts": ["api.anthropic.com", "github.com"]}
    },
    "roles": {
      "code-review": {"network": {"hosts": ["api.anthropic.com"]}}
    },
    "operations": {
      "qa": {
        "container": {
          "engine": "docker",
          "worker_image": "harness-worker:local",
          "proxy_image": "harness-proxy:local"
        },
        "environment": [],
        "network": {"hosts": ["pypi.org", "files.pythonhosted.org"]},
        "filesystem": [{"resource": "cache", "path": "/home/me/.cache/uv", "access": "write"}]
      }
    }
  },
  "execution_policy": {
    "worker_execution_timeout_seconds": 14400,
    "qa_command_timeout_seconds": 3600,
    "stop_grace_seconds": 30
  }
}
```

- `container.worker_image` is required. `engine` is `docker` (the default) or `podman`.
  `proxy_image` is required when `network.hosts` is not empty.
- `access_policy.defaults.container` is required when the executor is selected and `defaults` is
  set. Without `defaults`, `access_policy.operations.qa.container` is required. `harness health`
  and the schema reject a configuration without either.
- `mode` must be `sandbox` or `inherit`. The executor refuses `unsandboxed`.
- A `roles.<role>` or `operations.qa` override replaces each component that it names as a whole,
  for example the complete `container` object or the complete `environment` list. The components
  it does not name come from `defaults`.
- QA runs in containers only when `access_policy.operations.qa.container` is set. Without it, QA
  stays on the host, even when `defaults.container` is set.
- `worker_execution_timeout_seconds` is the deadline of a worker container, and
  `qa_command_timeout_seconds` is the deadline of one QA command. At a deadline the runtime stops
  the container with `stop_grace_seconds` of grace, then kills it.
- The approval pins the resolved plan. A configuration change after `dispatch propose` does not
  change that dispatch: cancel it and propose again to apply the change.

## Container QA with in-process roles

`access_policy` applies to a worker role only through `defaults` or the role's own
`roles.<role>` override. A role that neither names gets the plan it had without `access_policy`
and launches as before, `in-process` included. So QA can run in containers while the worker roles
stay in-process: name the container in `operations.qa` only.

```json
{
  "extensions": {"runtime_access": "docker"},
  "access_policy": {
    "operations": {
      "qa": {
        "mode": "sandbox",
        "container": {"engine": "podman", "worker_image": "harness-worker:local"},
        "network": {"hosts": []}
      }
    }
  }
}
```

Without `defaults`, a `roles.<role>` override puts that role under the executor too, so it needs
its own `container`; config load names an override without one in a warning. With `defaults`
set, every role gets the authored plan. Then each `in-process` role is named in a
config-load warning, for example `orchestration extensions.runtime_access 'docker' blocks
in-process role 'developer': set its transport to external, or remove access_policy.defaults and
access_policy.roles.developer`, and `dispatch preflight` blocks it.

## Worker image compatibility

The executor accepts any image of the project that meets these conditions:

- The image contains `/bin/sh`, because each QA command runs as `/bin/sh -c '<command>'`.
- The image contains the interpreter of the adapter's shebang line and every tool the agent uses,
  for example `git` and the agent CLI.
- The image works under an arbitrary user id. A rootful engine runs the container as the host
  `uid:gid`, which usually has no `/etc/passwd` entry in the image.
- The image does not depend on its own home directory. `HOME` is a tmpfs at `/harness-home`, so
  files that the image puts in a home directory are not visible to the worker.
- The image needs no `ENTRYPOINT`, `CMD` or `USER`: the runtime sets the entrypoint, the user and
  the working directory. Do not declare `VOLUME`: its anonymous volumes stay after the container
  is removed.
- The image contains no secret. Pass credentials by name through `environment` (see below).

The runtime starts every container with `--pull never`, `--cap-drop ALL` and
`no-new-privileges`. It sets `HOME`, a `safe.directory=*` Git setting through `GIT_CONFIG_COUNT`,
`GIT_CONFIG_KEY_0` and `GIT_CONFIG_VALUE_0`, and the marker `HARNESS_EXECUTOR=docker` for every
engine. Each plan root is mounted at the same absolute path, read-only for `read` access and
read-write for `write` access, and there are no other mounts. The host `~/.gitconfig` is not
mounted: set the Git identity in the repository configuration or pass it by name through
`environment`.

## Build the images

Run these commands in the target project. The optional base image
`.harness/container/Dockerfile.sandbox` is a pinned Debian slim image with `git`, `curl`, `jq`,
`ca-certificates`, Python 3 with `uv`, and Node.js with `npm`:

```bash
docker build -f .harness/container/Dockerfile.sandbox -t harness-sandbox:local .harness/container
podman build -f .harness/container/Dockerfile.sandbox -t harness-sandbox:local .harness/container
```

Use it as the base of your own worker image and add your toolchain and agent CLI, each pinned to a
version:

```dockerfile
FROM harness-sandbox:local
RUN npm install --global @anthropic-ai/claude-code@<version>
```

```bash
docker build -f Dockerfile.worker -t harness-worker:local .
podman build -f Dockerfile.worker -t harness-worker:local .
```

Build the egress proxy image from the installed payload:

```bash
docker build -f .harness/container/Dockerfile.proxy -t harness-proxy:local .harness/container
podman build -f .harness/container/Dockerfile.proxy -t harness-proxy:local .harness/container
```

### QA image with Rust

A ticket-diff QA plan always selects the `cargo` stages of a change under `native/`, whatever the
executor: there is no stage filter by executor. Build the optional QA image
`.harness/container/Dockerfile.qa` on top of `harness-sandbox:local`. It adds `make`, a C
toolchain (`build-essential`) and a pinned minimal Rust toolchain whose `CARGO_HOME` is writable
for the arbitrary uid of the container:

```bash
docker build -f .harness/container/Dockerfile.qa -t harness-qa:local .harness/container
podman build -f .harness/container/Dockerfile.qa -t harness-qa:local .harness/container
```

Name `harness-qa:local` in `access_policy.operations.qa.container.worker_image` and repeat
`dispatch propose`. Allow `index.crates.io` and `static.crates.io` in `network.hosts` when the
gate downloads crates.

An image without a gate executable stops the QA with an explicit environment reason:

- With `qa_preparation` declared, a container QA brief pins a `command -v <name>` check of every
  bare executable that a gate command starts with, after the project's preparation and again as an
  environment probe. A missing `cargo` fails that check, so the QA stops before any gate command.
  The outcome depends on the declared diagnosis facts:
  - With `qa_environment_probes` and `qa_project_file_checks` both declared and every project-file
    check passing, the failed probe confirms an environment cause. The QA stops as a new attempt
    without a report; the error names the executable, the gate command and the image remedy.
  - Without `qa_environment_probes` or without `qa_project_file_checks`, a failed probe confirms no
    cause: the diagnosis is `unknown`. `qa run` records a `blocked` report whose failed
    `preparation` stage is the `command -v cargo` check, with the blocker
    `coordinator triage required; no automatic retry` and no image remedy. The missing executable
    appears only in the failed check command and its diagnostics.
- Without `qa_preparation`, the gate command ends with exit 127 (or 126), which the runtime
  classifies as `tooling`. The QA report is recorded as `blocked`, a retry reruns QA on the same
  candidate without spending a developer retry, and `batch auto-decide` stops with
  `qa-environment-failure` and the image remedy.

`dispatch propose` pins the image id of each tag in the brief field `runtime_images`, and
`dispatch create` observes the images again. A send or QA run whose image changed after the
approval is refused with `approval_mismatch`. After a rebuild, cancel the dispatch and repeat
`dispatch propose`: an approval is never reused for another image.

## Caches

The worker keeps nothing between containers. Only the `cache` resources of the plan give it
persistent storage: each one is mounted at the same path with its own access. A relative `path`
resolves against the dispatch worktree. The executor creates no named volume and no long-lived
container. To use a cache from a tool, point the tool at that path through the item's `variable`
(see below) or through a variable passed by name in `environment`.

### Cache variable

A `cache` item may name an environment variable in `variable`. The executor passes
`--env <variable>=<resolved cache path>` to every container of the plan itself, so the path needs
no setup of the `harness-runtime serve` environment. The value is the cache root that the plan and
its digest already pin; it is not read from the serve environment and is not a secret.

- Only a `cache` item takes `variable`. The name matches `[A-Za-z_][A-Za-z0-9_]*`, is unique among
  the cache items of the component and is not also listed in `environment`.
- The name is not one the runtime sets itself: `HOME`, `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_0`,
  `GIT_CONFIG_VALUE_0`, `HARNESS_EXECUTOR`, `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`,
  `https_proxy`, `NO_PROXY`, `no_proxy`, `TMPDIR`, `TMP`, `TEMP`, `GIT_CEILING_DIRECTORIES`,
  `HARNESS_VERIFY_COLD` and `CARGO_TARGET_DIR`.
- A cache item without `variable` keeps the plan shape and digest it had before the field existed.

### Cargo cache for QA

Keep the cargo download cache between QA runs with a `cache` item of `operations.qa` (ADR 0032):

```json
"operations": {
  "qa": {
    "container": {"worker_image": "harness-qa:local", "proxy_image": "harness-proxy:local"},
    "network": {"hosts": ["github.com", "index.crates.io", "static.crates.io"]},
    "filesystem": [
      {
        "resource": "cache",
        "path": "/abs/path/to/project/.harness/.sandboxes/cache/cargo",
        "access": "write",
        "variable": "CARGO_HOME"
      }
    ]
  }
}
```

- Create the directory before the first run: `mkdir -p .harness/.sandboxes/cache/cargo`. The bind
  mount and the write probe of the operation need an existing directory.
- Use an absolute path in the main checkout. A relative path resolves against the dispatch
  worktree, so every worktree would get its own cache.
- `CARGO_HOME` replaces the image default `/usr/local/cargo` only for the registry and Git caches;
  the toolchain stays in `RUSTUP_HOME` of the image, and `cargo` stays on `PATH`.
- The crates.io hosts stay explicit in `network.hosts`: the cache adds no network access.
- Repeat `dispatch propose` after you change the cache item: it is part of the plan digest.

Every QA run also sets `CARGO_TARGET_DIR=<run root>/cargo-target`. All cargo stages and workspaces
of one run share this build directory, so the second and later stages reuse the dependencies built
by the first. The directory is removed with the run root, so compiled code of one candidate never
reaches the run of another candidate. A plan `environment` name `CARGO_TARGET_DIR` never overrides
the run's value. The launch evidence records only the names of these settings; their values appear
only in the container argv.

The download cache is writable by the candidate's commands. cargo verifies the checksums of the
downloaded archives in `registry/cache`, but not of the unpacked sources in `registry/src`. Clear
the directory if you suspect a candidate changed it: `rm -rf .harness/.sandboxes/cache/cargo/*`.

### Measure QA time before and after the cache

1. Pick a candidate whose ticket-diff plan has at least two cargo stages.
2. "Before": run `harness-runtime serve` built from a commit without the cargo cache and no
   `variable` in the QA cache item. "After": rebuild `harness-runtime` from a commit with the
   cache, restart `harness-runtime serve` and add the cargo cache item above with an empty
   directory.
3. Run `qa run` twice in a row on the same candidate for each setup.
4. Compare the stage durations of the `stage-evidence.v1` records of each run.
5. Check the stderr of the cargo stages: in the second run with the cache, no line contains
   `Downloaded` or `Downloading crates`, and `Compiling libsqlite3-sys` appears at most once per
   run.
6. Record the measured durations in the pull request.

## Environment by name

`environment` lists variable names, never values. The container receives each name as
`--env NAME` without a value, and the engine takes the value from the environment of
`harness-runtime serve`. Restart `harness-runtime serve` after you change a value. The value never
reaches the configuration, the brief, a digest, an argv, evidence or a log.

- The names are part of the plan digest. A name that you add after `dispatch propose` does not
  reach that dispatch.
- A name that is missing from the runtime environment is a blocker of `dispatch preflight` and of
  the send.
- The executor sets some names itself, and a plan must not list them: `HOME`, `GIT_CONFIG_COUNT`,
  `GIT_CONFIG_KEY_0`, `GIT_CONFIG_VALUE_0` and `HARNESS_EXECUTOR`. With a non-empty
  `network.hosts`, the executor also sets `HTTP_PROXY`, `HTTPS_PROXY`, `http_proxy`,
  `https_proxy`, `NO_PROXY` and `no_proxy`.
- Agent authentication files are not mounted. An agent must authenticate through a variable.
  For Claude Code, list `ANTHROPIC_API_KEY` for an API key, or `CLAUDE_CODE_OAUTH_TOKEN` for a
  subscription: create that token on the host with `claude setup-token` and set it in the
  environment of `harness-runtime serve`.

## Network allowlist

- With an empty `network.hosts`, the container gets `--network none` and no proxy.
- With hosts, every dispatch (and every QA run) gets its own `--internal` network and an egress
  proxy sidecar from the pinned proxy image. The proxy is the only route out. The worker receives
  the proxy URL in `HTTP_PROXY` and `HTTPS_PROXY` (also in lower case), and
  `NO_PROXY=localhost,127.0.0.1,::1`.
- The proxy forwards plain HTTP and `CONNECT` tunnels only. Ports 80 and 443 are allowed.
- The target host must equal one listed host. The match ignores case and a trailing dot, and it
  allows no wildcard and no subdomain. An IP literal is refused even when it is listed.
- The proxy resolves the host once and refuses it when any answer is a loopback, link-local,
  unspecified or multicast address. Everything else gets `403`.
- List the host of the model API explicitly, for Claude Code `api.anthropic.com`, and every other
  host that the agent CLI contacts: an unlisted host gets `403`. Git remotes over ssh and other
  non-HTTP protocols do not work. A tool that ignores the proxy variables has no network.

## Blockers

`dispatch preflight` lists every blocker with its remedy, and none of them creates a container.

| Blocker | Remedy |
| --- | --- |
| The role transport is not `external` | Set the role's `assignment_plans` transport to `external`, or remove `access_policy.defaults` and `access_policy.roles.<role>` so the role keeps its legacy in-process launch. |
| The plan has no `container` component | Set `access_policy.defaults.container.worker_image`. |
| `network.hosts` is not empty and no `proxy_image` is set | Build the proxy image and set `container.proxy_image`, or set `network.hosts` to `[]`. |
| `mode` is `unsandboxed` | Set the mode to `sandbox` or `inherit`. |
| `environment` lists a name that the executor sets | Remove the reserved name. |
| The host is not Linux, or the repository uses the file ledger | Run on Linux; run `harness-runtime migrate`, then `harness-runtime serve`. |
| The engine is unavailable | Start the engine and put its CLI on the `PATH` of `harness-runtime serve`. |
| The engine mode cannot be determined from `info` | Use the real engine CLI that the configuration names. |
| Remote Podman or Docker `userns-remap` | Use a local engine without user namespace remapping. |
| An image is missing | Build or pull the image yourself, then repeat `dispatch preflight` and `dispatch propose`. |
| A variable of `environment` is missing in the runtime environment | Set it for `harness-runtime serve` and restart the runtime. |
| A plan root exposes an engine socket or a runtime directory, contains `,`, `"` or a line break, or overlaps `/harness-home` | Move the resource; mounts never include the engine socket or the runtime's own files. |
| An image changed after `dispatch propose` (`approval_mismatch`) | Restore the pinned image, or cancel the dispatch and repeat `dispatch propose`. |

## Cleanup

- Every object gets the labels `harness.dispatch`, `harness.repository`, `harness.plan_digest`,
  `harness.operation` and `harness.execution`. A worker container is named
  `harness-<dispatch_id>`, its proxy `harness-<dispatch_id>-proxy` and its network
  `harness-<dispatch_id>-net`.
- While a worker runs, every reconcile of the runtime replaces a snapshot of its streams
  (`executions/<id>/stdout.log` and `stderr.log`) under the runtime store. When it exits, the
  runtime saves its streams there, records the exit code, then removes the worker, the proxy and
  the network in that order. Reconcile repeats an incomplete removal.
- A failed launch removes the objects that it created, newest first. The execution becomes `lost`,
  the dispatch becomes `blocked`, and the runtime never launches it again.
- Each QA command runs with `--rm --init`. The proxy and the network of a QA run live for the
  whole run and are removed at its end.
- The harness never stops a running worker without an explicit command. To stop one, run
  `docker stop harness-<dispatch_id>` (or `podman stop`).
- `harness cleanup <repo>` lists the objects of this repository that have no live owner and removes
  them with `--apply`. It skips a worker that is still running and the objects of a live execution.
- The executor creates no named volume, and the runtime never removes a volume.

## Reports from a container

A worker in a container cannot change the ledger. Worker roles mount `shared_storage` read-only,
and the runtime socket is not mounted. So `dispatch self-report`, `dispatch heartbeat` and
`report submit` do not run inside the container. The coordinator on the host does the first two
for the worker:

- **Self-report.** The architect, developer and code-review roles need a model self-report and a
  worktree attestation before their report is accepted. `dispatch wait`, `dispatch status
  --dispatch` and `report submit` read the snapshot of the worker's stdout while the container
  runs, and its saved stdout after it exits, so a short worker that exits before any of them runs
  is proven too. Only complete lines in the first 4 MiB of the stream count.
  The model comes from the first stream-json event `{"type": "system", "subtype": "init",
  "model": ...}`, and the checkout from the `checkout` resource of the approved plan, never from
  the worker. The coordinator records them through the same checks as `dispatch self-report`,
  with `source: container-host` and the evidence of the launch: the container id, the pinned image
  digests, the checkout and the executor `docker`. So the adapter must print stream-json.
- **Mismatch.** A model or checkout that differs from the brief is recorded with `match: false`,
  and `dispatch wait` returns `model_mismatch` or `worktree_mismatch`. The dispatch stays in its
  state while the container runs, because the store refuses `blocked` before the exit; the exit
  blocks it. Stop the worker yourself if it must not finish.
- **Heartbeat.** Each observation of the running container is the heartbeat of the dispatch
  (`heartbeat_note: container running`). A container without an `init` event still ends in
  `startup_timeout` with `model-self-report-missing`.
- **Events.** `dispatch observe` and the web console read the same snapshot, so the steps of the
  worker appear in its progress view.

The worker writes its completion report to the brief's `report_staging_path`, which is inside the
writable artifacts root `.harness/.sandboxes/scratch`, and may exit right after. The coordinator
or a human records that report on the host with `report submit --file <path>`:

- Submitted while the container runs, the report waits for the exit and is recorded then.
- If the worker exits first, and its host-side self-report matched, the dispatch stays live with
  `staged_report`, and `dispatch wait` returns the event `report_staged` with
  `report_staging_path`. The coordinator then runs `report submit --file` with that path.
- If the worker exits with no staged report, the dispatch becomes `blocked` with
  `worker-exited-without-report`.

## Agent adapter in a container

The initial code-review brief points to changed files and related checks. When the review needs
more context, the Claude worker prompt names the adapter's `context --section` command. It reads
one field of the pinned package from shared read-only storage and checks the package hash from the
brief before printing. Cleanup retains this export while the dispatch may use it.

Use the shipped Claude Code adapter:

```bash
python .harness/orchestration/coordinator.py --repo <repo> dispatch send --dispatch <dispatch-id> \
    --adapter <repo>/.harness/adapters/claude_worker.py
```

`dispatch send --adapter <path>` runs the adapter as the container entrypoint with the arguments
`dispatch --repo <repo> --brief <brief>`. The adapter must be inside a plan root at the same
absolute path: a file under the main checkout's `.harness/` (the read-only `shared_storage` root)
or a tracked file in the dispatch worktree. A `.py` adapter runs with the image's `python3`;
any other adapter must be an executable file.

With `HARNESS_EXECUTOR=docker`, which the executor sets, `claude_worker.py`:

- runs `claude -p` in the foreground with `--input-format stream-json` and
  `--output-format stream-json --verbose`, so the host reads the `init` event and the steps. The
  adapter checks a native Bash write probe before it sends the task and forwards `init` to the host;
- passes the brief's `allowed_tools` with `--permission-mode dontAsk` and the incoming reports
  directory with `--add-dir`; a read-only role also gets `Edit(//<report_staging_path>)` and can
  write only its report;
- asks the worker to write the report to `report_staging_path` and stop, and never to run
  `dispatch self-report`, `dispatch heartbeat` or `report submit`, which cannot run in the
  container.

The worker image needs `python3`, `git` and the `claude` CLI on its `PATH`. The configuration
lists `ANTHROPIC_API_KEY` (or `CLAUDE_CODE_OAUTH_TOKEN`) in `environment` and `api.anthropic.com`
in `network.hosts`. An action that needs approval and is outside the brief's `allowed_tools` is
denied, because a non-interactive session cannot ask a human.

For a Gemini CLI container worker, use the shipped Gemini ACP adapter:

```bash
python .harness/orchestration/coordinator.py --repo <repo> dispatch send --dispatch <dispatch-id> \
    --adapter <repo>/.harness/adapters/gemini_worker.py
```

With `HARNESS_EXECUTOR=docker`, `gemini_worker.py`:

- runs `gemini --acp` over stdio with `-m <resolved_model>`, a generated `--policy` TOML file
  (never `--yolo` or `--approval-mode yolo`), and `--include-directories` for the incoming reports
  directory and any writable cache directories in the plan;
- checks `models.currentModelId` (and `cwd` when returned) from `session/new`, proves native write
  access via `worker_write_probe.py` in the same session, and emits
  `{"type": "system", "subtype": "init", "model": "<observed_model>"}` on stdout so host
  attestation (`container_attestation.init_model()`) records the exact model;
- filters every `session/request_permission` callback against `brief["allowed_tools"]` (and for
  read-only roles, strictly against the canonical `report_staging_path` without symlinks);
- asks the worker to write the report to `report_staging_path` and stop, and never to run
  `dispatch self-report`, `dispatch heartbeat` or `report submit`.

The worker image needs `python3`, `git` and the `gemini` CLI on its `PATH`. Keep Google API hosts
(such as `generativelanguage.googleapis.com`) and authentication variables (`GEMINI_API_KEY`) in
the project-owned `access_policy` (`network.hosts` and `environment`); the runtime ships no
built-in network or credential presets.

An adapter for another agent follows the same rules: print stream-json with the `init` event,
put the prompt before variadic options, write the report to `report_staging_path`, run no
coordinator command and exit with the agent's exit code.

### Credentials in the logs

The runtime saves the worker's stdout and stderr under `.harness`, which every container worker
mounts read-only. In those logs it replaces the value of each `environment` name of the plan
that is at least 8 bytes long with `[redacted:<name>]`, in the snapshot of a running worker and
in the logs saved at its exit.

### Project hooks

The project hooks run in a container too: `coordinator.py worktree create` copies
`.claude/hooks/` and the hook settings into the issue worktree. A worktree that another command
created does not have them, because Git does not track them. The shipped adapters start no worker
without the hooks.

`harness health` (`orchestration.worker_binaries`) checks, for each role in a container, that
the engine is on the `PATH` of `harness-runtime serve` and that the worker and proxy images are
in the engine's local image store.

## Running inside distrobox

Run `harness-runtime serve` and the coordinator on the host, not inside a distrobox container.
The executor reads the engine, SELinux and cgroups of the machine where `harness-runtime serve`
runs, and it mounts every plan root at the same absolute path, so the runtime needs the host's
engine and the host's paths.

When the agent itself works inside distrobox, the runtime still runs on the host. Then every plan
root must have the same absolute path in the distrobox container and on the host, which holds for
the home directory that distrobox shares.

A runtime started inside distrobox, with a `podman` on its `PATH` that calls
`distrobox-host-exec`, has failed with this message. The likely cause, not verified further, is that
the runtime starts the engine CLI with its own environment, and the shim does not detect the
distrobox container there. The fix is the same: start the runtime on the host.

```text
the podman engine is unavailable: You must run distrobox-host-exec inside a container!
```

The Podman smoke checks SELinux by reading `/sys/fs/selinux/enforce`. Run inside a container on
a host with SELinux enforcing, the smoke has failed with the message below. Run the smoke
on the host.

```text
HARNESS_REQUIRE_PODMAN_SMOKE=1, but the smoke needs SELinux in enforcing mode
```
