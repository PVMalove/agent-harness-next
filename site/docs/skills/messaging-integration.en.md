# Messaging Integration

## 1. Name and localization

- **English:** Messaging Integration
- **Russian (1:1):**

```text
Интеграция сообщений
```

## 2. Full description

Messaging Integration is the write role for outbox, message schema and routing, retry and dead-letter queue boundaries. It replaces the [developer](developer.md) in a batch created with `--writer-role messaging-integration`; [`batch preflight`](../guides/orchestration/run.md) takes the same flag. The brief pins the issue [worktree](../concepts/worktrees.md), the start SHA, the write scope and the verification commands; the report and retries follow the common contract of write roles.

A batch has one write role. When a ticket needs both a messaging change and a service change, split them into dependent tickets.

Its scope is the brief's allowed paths for messaging or infrastructure, without unrelated service changes. Its output is a compatible change with its delivery and failure-handling consequences, proved by the project's contract, routing and failure-path checks.

## 3. Contracts

- **Input (Input/Brief):** an immutable brief with the allowed messaging paths, the contract, the routing and retry/DLQ rules, the DoD, and the required checks.
- **Output (Output/Report):** the commit SHA of the compatible change; the list of files and checks; delivery/failure consequences, risks, blockers, and the next gate.

## Source

[messaging-integration.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/messaging-integration.md)

## See also {#see-also}

- [The Database Migrations role](database-migrations.md): the write role for schema and data migrations.
- [/developer and the developer role](developer.md): how a change is made and what the report contains.
- [Run and report](../guides/orchestration/run.md): the commands that create a batch, dispatch roles, and accept reports.
- [Roles and transport](../getting-started/settings/orchestration/roles.md): which runtime, model, and effort a role gets.
- [The Code Review role](code-review-role.md): the mandatory review of a candidate in the pipeline.
