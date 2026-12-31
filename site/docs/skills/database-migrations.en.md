# Database Migrations — Database migrations

## 1. Name and localization

- **English:** Database Migrations
- **Russian (1:1):**

```text
Миграции базы данных
```

## 2. Full description

Database Migrations is the write role for schema and data boundaries. It replaces the [developer](developer.md) in a batch created with `--writer-role database-migrations`; [`batch preflight`](../guides/orchestration/run.md) takes the same flag. The brief pins the issue [worktree](../concepts/worktrees.md), the start SHA, the write scope and the verification commands; the report and retries follow the common contract of write roles.

A batch has one write role. When a ticket needs both a migration and a service change, split them into dependent tickets.

Its scope is the brief's allowed paths for the database or infrastructure, without unrelated service changes. Its output is a migration with its rollout and rollback considerations, proved by the project's migration and compatibility checks.

## 3. Contracts

- **Input (Input/Brief):** an immutable brief with the schema/data change, the allowed paths, the compatibility strategy, the DoD, the prohibitions and the migration checks.
- **Output (Output/Report):** the migration commit SHA; changed files; the migration/compatibility check results; the rollout/rollback conditions, risks, blockers and the next gate.

## Source

[database-migrations.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/database-migrations.md)

## See also {#see-also}

- [The Messaging Integration role](messaging-integration.md): the write role for queues and messages.
- [/developer and the developer role](developer.md): how a change is made and what the report contains.
- [Run and report](../guides/orchestration/run.md): the commands that create a batch, dispatch roles, and accept reports.
- [Roles and transport](../getting-started/settings/orchestration/roles.md): which runtime, model, and effort a role gets.
- [The Code Review role](code-review-role.md): the mandatory review of a candidate in the pipeline.
