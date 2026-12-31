# QA: обеспечение качества

Источник: [`harness/orchestration/roles/qa.md`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/qa.md) и общий контракт [`common.md`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/common.md).

## 1. Название и локализация

- **Английское название:** `QA`
- **Русский перевод:**

```text
Обеспечение качества
```

## 2. Полный перевод манифеста роли

<div class="ah-skill-text" markdown="1">

```yaml
name: qa
mode: read-only
required_capabilities:
  - independent-verification
```

### QA

Используйте эту роль, когда нужна независимая проверка. Ни одна сессия воркера её не получает: координатор запускает QA через [`qa run`](../guides/orchestration/qa.md), а clean-room QA runner выполняет `verification_commands` brief на точном кандидате и сам пишет отчёт. Адаптер воркера отклоняет QA-brief, а `report submit` отклоняет QA-отчёт, написанный вручную.

Для [bugfix batch](../guides/fix-bug.md) план QA выбирает область `ticket-impact`: тесты diff самого тикета и тесты, которые анализ влияния связывает с изменёнными модулями. План расширяется до `full`, если задан `--qa-scope full`, влияние хотя бы одного изменения неизвестно или выборка пуста.

Если критерий приёмки называет команду из `verification_commands` проекта, план `ticket-diff` или `ticket-impact` заканчивается отдельной стадией для каждой такой команды (`acceptance_commands`), если её ещё не запускает другая стадия. Полному плану дополнительная стадия не нужна: он и так запускает весь гейт.

Отчёт перечисляет каждую утверждённую команду в `checks_run`; команда, до которой прогон не дошёл, получает `not_run`. Упавшая команда ведёт к developer-retry. QA никогда не меняет production-код и не пишет тесты и fixtures, которые доказывают изменение.

Если batch зафиксировал политику мутаций, после принятого QA на том же кандидате выполняется фаза [`mutation-qa`](../guides/mutation-qa.md), иначе batch переходит к публикации.

</div>

## 3. Контракты

- **Вход (Input/Brief):** неизменяемый brief, candidate commit/SHA, критерии приёмки и независимые команды проверки.
- **Процесс (Process):** координатор запускает `qa run`; модельного воркера нет.
- **Выход (Output/Report):** отчёт clean-room QA runner: каждая утверждённая команда в `checks_run` со статусом `pass`, `fail` или `not_run`; `changed files: none`, `commit SHA: not applicable — read-only role`.

## Источник

[qa.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/qa.md)

## Смотрите также {#see-also}

- [Чистый QA](../guides/orchestration/qa.md): как работает clean-room прогон, его область и очередь.
- [QA gate и Release Gate](../guides/qa-gate.md): какая проверка где запускается и что она подтверждает.
- [Мутационный QA](../guides/mutation-qa.md): как включить проверку силы тестов и что делать с её результатом.
- [Роль Verification](verification.md): повтор проверок после сбоя инфраструктуры.
- [Верификация](../getting-started/settings/orchestration/verification.md): команды QA, области прогона и связанные настройки.
