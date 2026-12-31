# Architecture

Policy and execution are separate. Python makes decisions. The Rust runtime stores operational state
and starts processes. Git stays the owner of history and candidates.

<div class="ah-cards">
  <a class="ah-card" href="overview/">
    <span class="i">◇</span>
    <b>Overview</b>
    <span>Layers and ownership, the delivery model, the Discovery Pipeline, and trust boundaries.</span>
  </a>
  <a class="ah-card" href="runtime/">
    <span class="i">⌁</span>
    <b>Rust runtime</b>
    <span>The process and IPC, the runtime store, the supervisor and OCI, reconcile, verification, and security.</span>
  </a>
  <a class="ah-card" href="../getting-started/">
    <span class="i">✓</span>
    <b>Quick start</b>
    <span>Requirements, installation, connecting to a project, and the first commands.</span>
  </a>
</div>

## How to read

Start with the overview. It explains who owns what and why the runtime store is the only writer of
operational state. Then go to the Rust runtime page, which covers the process, IPC, the store, the
supervisor, and the failure domains. The [Orchestration overview](../backend-orchestration.md) describes how to
use this model at work.

The full normative contracts stay in the architectural decisions of the
[repository](https://github.com/PVMalove/agent-harness-next). These pages explain the model and do not replace
them.

## See also {#see-also}

- [Architecture overview](overview.md): who owns what and where the trust boundaries run.
- [Rust runtime](runtime.md): the process, the store, stopping and the failure domains.
- [How Harness works](../harness-guide.md): the same system from the user's point of view.
- [Project structure](../project/structure.md): which files appear in the target repository.
- [Worktrees](../concepts/worktrees.md): how tasks work in separate directories.
