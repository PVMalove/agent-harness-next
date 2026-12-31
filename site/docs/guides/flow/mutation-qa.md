# Flow и мутационный QA

[Мутационный QA](../mutation-qa.md) вносит в код мелкие изменения и проверяет, что тесты их замечают. Если
он включён, публикация ждёт принятый отчёт роли `mutation-qa` и во [flow](../custom-flows.md). Harness не
добавляет эту стадию в ваш граф, поэтому поставьте её сами.

## Когда стадия нужна {#when}

Стадию требует политика
[`quality_metrics.mutation`](../../getting-started/settings/project.md#qa-quality_metricsmutation) с `mode: advisory` или
`mode: blocking`. Batch закрепляет политику при создании.

| Flow | Что нужно сделать |
| --- | --- |
| [`builtin-backend`](ready-made.md#builtin-backend) | Ничего: стадия появляется сама, когда политика включена. |
| Свой flow со стадией публикации | Поставить `mutation-qa` между `qa` и стадией с `"purpose": "publish"`. |
| Свой flow без стадии публикации | Стадия не требуется. |
| Любой flow при `mode: off` | Стадия не требуется. Уберите её из своего графа: без политики coordinator отказывается её запускать, и flow дальше не идёт. |

## Как поставить стадию {#stage}

```json
"mutation-qa": {
  "kind": "role",
  "role": "mutation-qa",
  "max_visits": 3,
  "on": {"completed": "publish", "changes_requested": "developer"}
}
```

Переход `completed` стадии `qa` направьте на `mutation-qa`. Стадия нужна на каждом пути, по которому новый
код доходит до публикации, в том числе после повторного исправления. К публикации может вести только её
переход `completed`: красный отчёт публикацию не открывает, даже если его одобрил человек на
`human-approval`.

Между `mutation-qa` и публикацией могут стоять другие стадии, если они не меняют код. Так устроен
[готовый frontend-flow](ready-made.md#frontend-rules): `mutation-qa` ведёт в нём на `pr-preparation`.

## Что проверяет batch create {#batch-create}

Если хотя бы один путь нарушает это правило, `batch create` отказывает и называет стадию публикации:

```text
flow 'api' reaches publish stage 'publish' without an accepted mutation-qa, and the project mutation policy requires that phase
```

Порядок `qa` и `mutation-qa` он не проверяет, а фаза запускается только после принятого `qa` того же кода.
[`harness flows`](../../reference/cli.md#flows) стадию в вашем графе тоже не требует, поэтому успешная
проверка файла не гарантирует, что batch создастся.

Фаза работает только на хосте. Поэтому при включённой политике `batch create` отказывает и тогда, когда для
QA или самой фазы настроен контейнер.

## Красный отчёт и повторы {#retries}

При `mode: blocking` отчёт получает исход `failed`, если тесты поймали меньше мутантов, чем требует порог.
Решение `retry` ведёт такой отчёт по переходу `changes_requested`, и разработчик усиливает тесты: повтор на
том же коде дал бы тот же результат. При `approval_policy: auto` coordinator возвращает работу сам, пока у
целевой стадии остались посещения. При `mode: advisory` низкая оценка не останавливает flow и попадает в
отчёт как риск.

Отчёт `blocked` означает, что фаза не дала оценки, например инструмент завершился с ошибкой. Coordinator
ждёт решения человека, а `retry` повторяет фазу на том же коде. Таких повторов не больше, чем задаёт
[`operations.mutation_qa.max_infrastructure_retries`](../../getting-started/settings/orchestration/access.md#mutation-qa).
Когда они исчерпаны, устраните причину, которую называет отчёт, и верните batch командой `batch rewind` к
стадии, которая пишет код, либо закройте его.

## Смотрите также {#see-also}

- [Мутационный QA](../mutation-qa.md): как фаза работает, инструменты по языкам и чтение отчёта.
- [project.json](../../getting-started/settings/project.md): поля политики `quality_metrics.mutation`.
- [Политика доступа](../../getting-started/settings/orchestration/access.md#mutation-qa): лимиты и ресурсы фазы в `operations.mutation_qa`.
- [Чистый QA](../orchestration/qa.md): проверка `qa`, после которой идёт мутационная фаза.
- [protect-hook-policy](../../hooks/protect-hook-policy.md): hook, который не даёт агенту менять политику мутаций.
- [Диагностика flow](troubleshooting.md): отказы `batch create` и остановки на стадии.
