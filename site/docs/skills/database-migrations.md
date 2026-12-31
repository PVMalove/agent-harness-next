# Database Migrations: миграции базы данных

## 1. Название и локализация

- **English:** Database Migrations
- **Русский (1:1):**

```text
Миграции базы данных
```

## 2. Полное описание

Database Migrations: write-роль для границ схемы и данных. Она заменяет [developer](developer.md) в batch, который создан с `--writer-role database-migrations`; тот же флаг получает и [`batch preflight`](../guides/orchestration/run.md). Brief закрепляет [issue-worktree](../concepts/worktrees.md), начальный SHA, область записи и команды проверки, а отчёт и retry идут по общему контракту write-ролей.

У batch одна write-роль. Если тикету нужны и миграция, и изменение сервиса, их делят на зависимые тикеты.

Область роли: allowed paths brief для базы данных или инфраструктуры, без несвязанных изменений сервиса. Результат: миграция с условиями rollout и rollback, подтверждённая проверками миграции и совместимости проекта.

## 3. Контракты

- **Вход (Input/Brief):** неизменяемый brief с изменением схемы или данных, разрешёнными путями, стратегией совместимости, DoD, запретами и проверками миграции.
- **Выход (Output/Report):** commit SHA миграции; changed files; результаты проверок миграции и совместимости; условия rollout и rollback, риски, блокеры и следующий gate.

## Источник

[database-migrations.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/database-migrations.md)

## Смотрите также {#see-also}

- [Роль Messaging Integration](messaging-integration.md): write-роль для очередей и сообщений.
- [/developer и роль developer](developer.md): как вносится изменение и что входит в отчёт.
- [Запуск и отчёты](../guides/orchestration/run.md): команды создания batch, dispatch и приёма отчётов.
- [Роли и транспорт](../getting-started/settings/orchestration/roles.md): какой runtime, модель и effort получает роль.
- [Роль Code Review](code-review-role.md): обязательное ревью кандидата в конвейере.
