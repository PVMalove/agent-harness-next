# Verification: повтор проверки candidate

Источник: [manifest роли](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/verification.md)
и [общий контракт](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/common.md).

## Перевод манифеста

```yaml
name: verification
mode: read-only
required_capabilities:
  - backend-development
```

Используйте роль только после того, как отчёт [developer](developer.md) остановился по операционной причине
(`verification-infrastructure`, `transport` или `context-pressure`), а candidate commit уже существует
и остался неизменным. Повторите утверждённые команды проверки на закреплённом candidate.
Не меняйте исходники, тесты, fixtures или состояние Git.

Успешный отчёт позволяет передать зарегистрированный candidate на обычную оценку риска.
Он не принимает candidate, не пропускает [ревью](code-review-role.md) или [QA](qa.md) и не меняет прежние доказательства.

Если часть задания не выполнена, перечислите каждый пункт в `incomplete_items` по общему контракту.
`target_role` может быть `verification` для суженного повтора на том же candidate,
или `code-review`. Суженный повтор verification всё равно запускает все утверждённые команды проверки.

## Когда использовать

Операционная ошибка помешала проверке уже созданного candidate. Если нужен новый код,
работа возвращается к developer по решению [coordinator](coordinator.md).

## Смотрите также {#see-also}

- [Роль QA](qa.md): независимый прогон проверок на точном кандидате.
- [/developer и роль developer](developer.md): как вносится изменение и что входит в отчёт.
- [Восстановление](../guides/orchestration/recovery.md): как продолжить batch после остановки или сбоя.
- [Решения и повторы](../guides/orchestration/decisions.md): когда принять отчёт, назначить retry или расширить scope.
