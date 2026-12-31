# Platforms

This page lists the platforms of Agent Harness Next and the CI jobs that check them. The source is `.github/workflows/verify.yml` and `.github/workflows/podman-smoke.yml`. Job
names match the names in GitHub Actions.

## Supported platforms

| Platform | What CI checks |
| --- | --- |
| Linux | Full harness test suite and clean-room install, `harness-runtime` (Rust tests, Unix domain socket, process supervisor), web console, site, fault matrix |
| Windows | Full harness test suite and clean-room install, `harness-runtime` over the named pipe and the Job Object supervisor |
| Docker (rootful) | End-to-end smoke: a worker dispatch and QA in containers |
| Fedora, SELinux enforcing, rootless Podman | End-to-end smoke of the container executor on a self-hosted runner |

No CI job checks macOS, so running on it is not confirmed. Rootless Docker is not covered:
`docker-smoke` checks rootful Docker only. The [Container](../getting-started/settings/container.md) page
describes what the host needs for containers.

## CI jobs

### Linux (`ubuntu-latest`)

| Job | What it checks |
| --- | --- |
| `lint` | ruff, mypy, `cargo fmt --check`, Clippy, public Git metadata |
| `rust` | `cargo test` of the `native/harness-runtime` workspace |
| `runtime-build` | The one debug build of `harness-runtime` that the other Linux jobs download |
| `docs` | Strict build of the public site |
| `verify` | Full `make verify`: harness tests and the clean-room install. On a pull request only the clean-room install; the tests run in separate groups |
| `console-spa` | Web console build, Vitest, and Playwright in Chromium |
| `diff-coverage` | Coverage of the lines a pull request changes |
| `docker-smoke` | The coordinator, the real `harness-runtime`, worktrees, and the store run a worker dispatch and QA in Docker containers |
| `fault-injection` | Fault and security boundary matrix: the coordinator against a debug build of `harness-runtime` |
| `parser-bundle`, `repo-map-bundle` | Offline tree-sitter parser bundle and the Repo Map tests on it |
| `verify-light` | Pull requests into `integration/**` only: `make lint`, `cargo fmt --check`, Clippy, a `harness-runtime` build, tests selected by the pull request diff, and public Git metadata |
| `verify-linux-unit`, `verify-linux-integration` | Pull requests only: the unit and integration test groups on Linux |
| `verify-test-groups` | Pull requests only: a roll-up node that fails if one of the three groups did not pass: unit and integration on Linux, unit on Windows |
| `private-terms` | Pull requests only: commits, branch, title, and body against the private term list |
| `changelog-fragment` | Ticket pull requests only, that is, not from `integration/*`, `release/*`, or the default branch: a `changelog.d/<issue>.md` [fragment](../guides/release.md) is present, and `CHANGELOG.md` and the version in `harness/VERSION` and `pyproject.toml` stay unchanged, except in a "Выпуск vX.Y.Z" PR. A documentation-only PR needs no fragment |
| `dashboard` | Summary page of the run: which jobs and tests failed and why. It checks nothing itself |

### Windows (`windows-latest`)

| Job | What it checks |
| --- | --- |
| `verify-windows (tests)` | Full harness test suite. On a pull request it confirms the result of `verify-windows-unit` |
| `verify-windows (clean-room)` | Clean-room install |
| `verify-windows-unit` | Pull requests only: the unit test group on Windows |
| `verify-windows-integration` | The integration test group on Windows. It does not run on a pull request because it takes long |
| `runtime-ipc-windows` | Runtime IPC contract tests over the named pipe in Python and Rust, and Rust tests of the Job Object supervisor |

### Fedora, SELinux, rootless Podman (self-hosted)

| Job | What it checks |
| --- | --- |
| `podman-smoke` | End-to-end smoke of the container executor on rootless Podman with SELinux in enforcing mode |

## When jobs run

- **A pull request into `integration/**`** gets the light path: `verify-light`, `docs`,
  `console-spa`, `parser-bundle`, `private-terms`, `changelog-fragment`, three test
  groups (unit and integration on Linux, unit on Windows), and `verify-test-groups`.
- **A pull request into other branches** gets the full path: every Linux and Windows job except `verify-light`
  and `verify-windows-integration`.
- **A push to `master`, the nightly run at 03:00 UTC, a manual run, and a call from the release workflow** also
  take the full path, with `verify-windows-integration` added. The jobs that need a pull request do not run:
  `diff-coverage`, `private-terms`, `changelog-fragment`, `verify-linux-unit`, `verify-linux-integration`,
  `verify-windows-unit`, and `verify-test-groups`.
- **`dashboard`** runs after all jobs on any path, whatever their result.
- **`podman-smoke`** never runs on a pull request: the repository is public, and the self-hosted
  runner accepts only a push that changes the container executor or the runtime, and a manual
  run. An offline runner does not hold pull request checks or a release.

## See also {#see-also}

- [Dependencies and environment](../getting-started/settings/environment.md): which tools your machine needs.
- [Container](../getting-started/settings/container.md): detailed Docker and Podman requirements.
- [Rust runtime](../architecture/runtime.md): how the runtime differs on Linux and Windows.
- [Releasing a version](../guides/release.md): how CI results let a release be published.
