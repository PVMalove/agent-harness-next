# Project structure

`harness init` leaves a verifiable snapshot in the project: the set of skills, hooks, and contracts
that the project lives with on its own. The source harness repository is not needed after the install — you can delete it, and
updates come with a separate command.

## Project tree

```text
<repo>/
├── .harness/            # managed snapshot: lock, skill registry, configuration
│   ├── instructions/    # guides and contracts for agents
│   ├── skills/          # installed skills
│   ├── project.json     # language, branches, checks, hooks, memory
│   ├── flows.json       # a custom pipeline, if the project created one
│   ├── standards/       # appears with the engineering standards
│   └── orchestration/   # appears with the backend-orchestration capability
├── .agents/             # skills visible through native skill discovery
├── .claude/             # rules (language rules included), agents, hooks and hook settings
├── docs/
│   └── adr/             # architectural decisions of the project (kept by skills)
├── AGENTS.md            # cross-runtime contract of the project
├── CLAUDE.md            # entry point for Claude Code
├── GEMINI.md            # entry point for Gemini CLI
└── CONTEXT.md           # glossary of terms and the domain model (kept by skills)
```

This tree appears with `engineering-suite` and `backend-orchestration`. The `project-foundation` and
`mattpocock-suite` builds install only the skills, `harness.lock`, the language rules and the entry points
(`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`): they have no `project.json`, guides or hooks.

For other AI clients, the installer writes hook configurations to their directories: `.codex/`, `.gemini/`,
`.agents/`, `.cursor/` and `.grok/`. The [Integrations](../getting-started/settings/integrations.md) page gives
the full list.

The installer does not create `docs/adr/` and `CONTEXT.md`: the
[`domain-modeling`](../skills/vendor/domain-modeling.md) and
[`grill-with-docs`](../skills/grill-with-docs.md) skills write them when terms and decisions appear in the project.

The installer manages the content of `.harness/`: edits to managed files show up in `diff` and are not
silently overwritten. Seed files, which the project edits for itself, are kept during an update
until you explicitly request their replacement.

## Contracts for agents

With `engineering-suite`, the project receives the operational guides
`.harness/instructions/{agent-prompt,artifacts,git-workflow,issue-tracker,test-author,triage-labels,worktrees}.md`
and `project-memory.md`, and `backend-orchestration` adds `container-executor.md`. These are the documents an agent follows to do the
work: branches and commits, tracker work, labels, temporary artifacts, project memory, worktrees, and the test
zone. The [Agents](../agents/index.md) section holds their texts. The guides
in the braces are seed files: the project edits them for itself, and an update never silently overwrites
those edits. `project-memory.md` and `container-executor.md` are managed files: harness updates them itself,
and the project does not edit them. `harness update` moves the guides from the former
`docs/agents/` directory together with the project's edits.

Every install receives the language rules `.claude/rules/technical-english.md` and
`.claude/rules/technical-russian.md`. Claude Code loads them into every session by itself; Codex reads
them through the pointer in `AGENTS.md`. The first rule governs English handoffs between agents, the
second governs Russian text for a human: chat replies, documentation, the changelog, and reports. With
`engineering-suite`, the rules for Git delivery, worktrees, token economy, and writing code are added.

The release guide and the Russian subagent descriptions stay in the source harness repository: in the target
project, they are either not needed or depend on its own rules.

## What is not installed

| What | Where it lives | Why |
| --- | --- | --- |
| Architectural decisions | Source harness repository | Contracts of the tool itself, not of the project |
| Specifications and task archives | Project tracker | The live source of truth is not copied |
| Diagrams | Source harness repository | Illustrations for the tool developer |
| Skill descriptions in Russian | Source harness repository | Documentation for humans, not an instruction for an agent |
| Developer guides | Source harness repository | The public versions live on this site |

## Snapshot and update

The install copies the snapshot and writes a lock with the hashes of the files that harness manages. After that,
`diff` shows the differences from the locked snapshot, and `update` pulls in the new capability version and
keeps local edits until you ask to overwrite them. The [Updating](../guides/update.md) guide describes the order.

An installed project lives independently of the tool clone: the hashes in the lock describe exactly what is
installed, not what currently lies in the source repository.

<span id="next"></span>

## See also {#see-also}

- [How Harness works](../harness-guide.md): which parts an installation has and why they are needed.
- [Project settings](../getting-started/settings/index.md): what each configuration file sets.
- [Skill discovery and profiles](../runtime-discovery.md): how an AI client finds skills in these directories.
- [CLI and configuration](../reference/cli.md): the `list`, `diff`, `update` and `uninstall` commands.
- [Architecture overview](../architecture/overview.md): how the snapshot relates to the CLI, the coordinator and the runtime.
