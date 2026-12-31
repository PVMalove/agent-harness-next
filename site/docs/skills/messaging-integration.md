# Messaging Integration: интеграция сообщений

## 1. Название и локализация

- **English:** Messaging Integration
- **Русский (1:1):**

```text
Интеграция сообщений
```

## 2. Полное описание

Messaging Integration: write-роль для границ outbox, схемы и маршрутизации сообщений, retry и dead-letter queue. Она заменяет [developer](developer.md) в batch, который создан с `--writer-role messaging-integration`; тот же флаг получает и [`batch preflight`](../guides/orchestration/run.md). Brief закрепляет [issue-worktree](../concepts/worktrees.md), начальный SHA, область записи и команды проверки, а отчёт и retry идут по общему контракту write-ролей.

У batch одна write-роль. Если тикету нужны и изменение сообщений, и изменение сервиса, их делят на зависимые тикеты.

Область роли: allowed paths brief для messaging или инфраструктуры, без несвязанных изменений сервиса. Результат: совместимое изменение с последствиями для доставки и обработки отказов, подтверждённое проверками контракта, маршрутизации и путей отказа.

## 3. Контракты

- **Вход (Input/Brief):** immutable brief с allowed paths сообщений, контрактом, правилами маршрутизации и retry/DLQ, DoD и required checks.
- **Выход (Output/Report):** commit SHA совместимого изменения; перечень файлов и проверок; последствия delivery/failure, риски, блокеры и следующий gate.

## Источник

[messaging-integration.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/messaging-integration.md)

## Смотрите также {#see-also}

- [Роль Database Migrations](database-migrations.md): write-роль для миграций схемы и данных.
- [/developer и роль developer](developer.md): как вносится изменение и что входит в отчёт.
- [Запуск и отчёты](../guides/orchestration/run.md): команды создания batch, dispatch и приёма отчётов.
- [Роли и транспорт](../getting-started/settings/orchestration/roles.md): какой runtime, модель и effort получает роль.
- [Роль Code Review](code-review-role.md): обязательное ревью кандидата в конвейере.
