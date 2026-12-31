# Code Review: ревью кода

## 1. Название и локализация

- **English:** Code Review
- **Русский (1:1):**

```text
Ревью кода
```

## 2. Полное описание

Code Review проверяет изменение независимо и только читает код. Эта роль обязательна для каждого риск-триггера из её манифеста: API и публичные контракты, миграции схемы и данных, outbox и очереди, маршрутизация схем сообщений, транзакции, авторизация и безопасность, конкурентность и повторные попытки, retry и DLQ. Другие изменения могут пройти через неё после явной оценки риска. Роль не меняет production code и не интегрирует проверяемую ветку.

Роль смотрит diff и [Context Package](../guides/orchestration/context.md), а не всё дерево. Если пакета не хватает, она эскалирует блокер и не обходит репозиторий целиком. Ось Spec сверяет кандидата с `definition_of_done` и `prohibited_changes` brief: изменение вне `allowed_paths` или вопреки запрету — выход за рамки задачи. Ось Standards применяет документированные стандарты репозитория и smell baseline навыка [`code-review`](code-review.md) (`smell-baseline.md`). Стандарты роль сначала берёт из слота `standards` Context Package и применяет чек-листы [библиотеки стандартов](../guides/standards-library.md) `C06` (ревью) и `C09` (наблюдаемость) с указанием источника. В отчёте она фиксирует diff и исходное требование как доказательства и возвращает две независимые оси: Standards и Spec. Их нельзя сводить в один балл или заменять одну другой. Пока нет отчёта по обеим осям, координатор не завершает high-risk batch: отсутствующий отчёт блокирует batch.

По каждому пункту `definition_of_done` полный review возвращает строку в `review.spec.criteria`: текст критерия, статус `met`, `missing` или `unverified` и доказательство. Для `unverified` роль может указать причину `unverified_reason`:

- `evidence-missing` — доказательства нет в кандидате или его тестах. Такой критерий, как и `missing`, роль цитирует в finding уровня `warning` или `blocker`;
- `environment` — доказательство появится только в CI или в среде, которой у batch нет. Роль записывает finding уровня `info`, в котором называет место и время появления доказательства, и рекомендует `accept`, если дефектов кода нет. При [`approval_policy: auto`](../getting-started/settings/orchestration/policies.md) координатор останавливается с причиной `review-deferred-evidence` и ждёт `override-warning` человека, а попытку developer-retry не тратит.

Команды критериев из `acceptance_commands` выполняет QA после review. Если остальная часть критерия выполнена, роль ставит ему `unverified` с причиной `environment`, и координатор переходит к QA без остановки.

Отклонение от буквы brief роль записывает как finding, но не требует из-за него retry автоматически. Если реализация функционально равна названной в brief или безопаснее её, роль ставит `warning` с этой оценкой. Тогда человек может записать `override-warning` и сохранить кандидата; при `approval_policy: auto` политика `override-warning` не выбирает, и ось с `warning` ведёт к retry. Правила delta-review лежат в `.harness/orchestration/roles/references/code-review-delta.md` и читаются, когда brief несёт `delta_review_of` или `delta_review_scope`. В `review.recommendation` роль ставит `accept` или `retry`. Какие severity вызывают автоматический retry, решает настройка `auto_retry_min_severity`.

## 3. Контракты

- **Вход (Input/Brief):** неизменяемый brief, зафиксированный diff или диапазон коммитов, исходная спецификация, стандарты проекта и список применимых риск-триггеров.
- **Выход (Output/Report):** раздельные findings Standards и Spec с severity; зафиксированные доказательства diff и требования; остаточные риски, блокеры и отметка, что production code не менялся.

## Источник

[code-review.md](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/roles/code-review.md)

## Смотрите также {#see-also}

- [/code-review](code-review.md): ревью ветки или PR по двум осям.
- [Роль QA](qa.md): независимый прогон проверок на точном кандидате.
- [/developer и роль developer](developer.md): как вносится изменение и что входит в отчёт.
- [Решения и повторы](../guides/orchestration/decisions.md): когда принять отчёт, назначить retry или расширить scope.
- [Review benchmark](../guides/review-benchmark.md): как измерить качество ревью на наборе примеров.
