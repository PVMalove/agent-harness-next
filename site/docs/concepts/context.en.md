# Context Package and context management

How long a step runs affects the context cost more than the volume of skills. One step can take many
rounds and hours, and the accumulated history gets in the way: the agent stops seeing the main point.
So the history is compressed at step boundaries, and an orchestration role receives the data it needs
as a prepared package, the Context Package.

## Context Package {#context-package}

[Orchestration](../backend-orchestration.md) roles do not collect context in a dialogue: the coordinator
assembles it before a role starts.

- **Contents.** The diff, the starting files with the reason for each, a bounded link graph from the
  [Repo Map](repo-map.md), the related tests, cards of architectural decisions and file hashes.
- **No model.** The package is assembled without calling an LLM, at pinned commits.
- **Immutability.** The role works with the package, not with what has since changed in the repository.
  The whole batch shares one package until a new candidate appears or an accepted architect report names
  other starting files.
- **Freshness.** Before every run, the coordinator compares the package commits and the hashes of the
  pinned memory and standards sources. If they changed, it does not give the stale package to the role
  and builds a new one.
- **Pointers instead of text.** [Project memory](memory.md) enters the package as pointers: title,
  status, path and hash. The source text is opened only when needed.
- **Budget.** The package has a token ceiling. If it does not fit, large files are replaced by an
  outline, then the excess decision cards are dropped. If that is not enough, the build fails and does
  not cut the data silently.

The package is kept in the orchestration records, so later you can find out which data the role worked
with. The [Context for roles](../guides/orchestration/context.md) chapter describes the contents, the
fields and the reasons why files are left out; the
[verification settings](../getting-started/settings/orchestration/verification.md#context) describe the
limits.

## Startup context {#startup-context}

The runtime loads instructions, rules and skill descriptions before the first message.
`harness context-budget` shows their size, and
[skill profiles](../getting-started/settings/skill-profiles.md) help reduce the skill set.

## Session hygiene

| Method | What it does | When |
| --- | --- | --- |
| History compression | Turns the history into a summary and keeps the recorded decisions | At a step boundary, after the decisions are recorded in the glossary, an ADR or the tracker |
| Full clear | Starts the session from a blank slate | Before a new ticket |
| Handoff document | Passes the state of the work to another session or model | When the work continues in another window |

The names and availability of these commands depend on the runtime. The rule is the same everywhere:
compress the history only where the decisions are already recorded outside the session.

## When to compress

Do not compress the history in the middle of a step: the agent loses its line of reasoning, and the
work starts over. When the decisions of a round are recorded in the glossary, an ADR or a ticket, you
can compress the history without loss: everything essential is already in files.

<span id="next"></span>

## See also {#see-also}

- [Context for roles](../guides/orchestration/context.md): how a package is registered and what it holds.
- [Repo Map](repo-map.md): where the link graph and signatures come from.
- [Project memory](memory.md): how to enable pointers to past decisions.
- [MCP server](mcp.md): how to read a registered package from an MCP client.
- [CLI and configuration](../reference/cli.md): the `context-budget` command and the others.
- [Glossary](../reference/glossary.md): exact definitions of Context Package and the related terms.
