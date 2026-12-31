# Несколько flow в проекте

Проекту с разными типами задач подходят разные pipeline: backend-тикету нужен архитектор, а UI-тикету
визуальное ревью. Поэтому в `.harness/flows.json` можно описать несколько
[flow](../custom-flows.md), а каждый тикет назовёт свой.

## Backend и frontend в одном проекте {#two-flows}

Проект может вести backend-тикеты по штатному pipeline, а frontend-тикеты по flow из файла. Для этого
возьмите файл из раздела [«Готовый frontend-flow»](ready-made.md#frontend) и замените в нём одну строку:

```diff
   "version": 1,
-  "default_flow": "frontend",
+  "default_flow": "builtin-backend",
```

Теперь проекту доступны два flow:

| Flow | Где описан | Для каких тикетов |
| --- | --- | --- |
| [`builtin-backend`](ready-made.md#builtin-backend) | Встроен в harness, в `flows` его не добавляют | Backend; batch без `--flow` тоже идёт по нему |
| `frontend` | `flows` в `.harness/flows.json` | UI |

Harness 2.5.0 отклоняет такой `default_flow`, поэтому нужна более новая версия. Ролям frontend-flow
нужны назначения в `assignment_plans`, как в [шаге 3](build.md#assignment) руководства. Проверьте оба
flow:

```bash
harness flows .
harness flows . --flow frontend
```

Первая команда печатает `"flow": "builtin-backend"` и `"selected_by": "default"`, вторая — стадии
frontend-flow.

## Как batch выбирает flow {#selection}

| Файл `.harness/flows.json` | Флаг `--flow` | По чему идёт batch |
| --- | --- | --- |
| Нет | Нет | Штатный pipeline |
| Нет | `builtin-backend` | Встроенный flow |
| Нет | Другое имя | `batch create` отказывает |
| Есть | Нет | `default_flow` |
| Есть | Имя из `flows` или `builtin-backend` | Названный flow |

Batch вида `bugfix` ([`/fix-bug`](../fix-bug.md)) идёт по своему маршруту: `default_flow` он не
использует, а `--flow` отклоняет. Если новый batch замещает через `--supersedes` batch без flow, он тоже
остаётся на штатном pipeline, и `--flow` ему передать нельзя.

## Как тикет получает flow {#ticket-flow}

[`/to-tickets`](../../skills/to-tickets.md) предлагает flow для каждого `afk`-тикета и называет причину,
а вы утверждаете выбор вместе с планом. Тикет `hitl` flow не получает. В опубликованном тикете flow
записан отдельным разделом:

```markdown
## Flow
frontend
```

В локальном трекере это строка `**Flow:** frontend`. В тикет, созданный раньше или вручную, добавьте
раздел сами. [`/implement`](../implement.md) читает его, до создания batch показывает flow, причину выбора
и стадии и передаёт `--flow` в `batch create`.

`/implement` останавливается и спрашивает вас, если:

- раздела `## Flow` нет, а `default_flow` равен `builtin-backend`;
- в тикете названо несколько flow;
- пути тикета относятся к разным flow, например к backend и frontend, даже если в тикете назван один.
  Такой тикет лучше разделить через `/to-tickets`: один batch проходит только один flow;
- пути тикета не подходят выбранному flow, например тикет с backend-файлами называет `frontend`;
- во flow из файла нет стадии `qa` или стадии с `"purpose": "publish"`: результат такого flow не примут
  `integration prepare` и `/to-pull-requests`.

Если раздела нет, а `default_flow` называет flow из файла, `/implement` берёт `default_flow`.

Flow исполняет только `/implement`, то есть тикет с [меткой `pipeline::full`](../../reference/labels.md).
[`/fast-implement`](../fast-implement.md) раздел `## Flow` не читает.

## Одновременная работа {#parallel}

Batch с разными flow могут работать одновременно, каждый в своём worktree. Для этого в
`.harness/orchestration.json` нужен
[`concurrency_budget`](../../getting-started/settings/orchestration/policies.md#concurrency-lease) не
меньше 2. По умолчанию он равен 1, а в новом файле из поставки — 5. Профиль ресурсов применяется к одному
worktree и не виден в другом.

## Смотрите также {#see-also}

- [Настройки проекта](../../getting-started/settings/index.md#flows): поле `default_flow` и правила графов.
- [Встроенные и готовые flow](ready-made.md): стадии `builtin-backend` и файл frontend-flow.
- [/implement](../implement.md): полный маршрут тикета от проверки до публикации.
- [/to-tickets](../../skills/to-tickets.md): как спецификация делится на тикеты с flow и метками.
- [Политики](../../getting-started/settings/orchestration/policies.md): параллелизм, повторы и согласование batch.
- [Диагностика flow](troubleshooting.md): почему `batch create` отклонил flow.
