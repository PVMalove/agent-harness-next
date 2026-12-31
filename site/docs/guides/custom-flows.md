# Flow: обзор и устройство

**Flow** — это pipeline, который проект описывает сам: какие роли работают над задачей, в каком
порядке, с какими скиллами и где решение принимает человек. Проект хранит его в файле
`.harness/flows.json`, а исполняет его coordinator
[backend-оркестрации](../backend-orchestration.md). Если файла нет, работает штатный pipeline. Flow
поддерживаются с версии 2.5.0.

Эта страница объясняет, как flow устроен. Собрать свой помогает пошаговое руководство
[«Свои скиллы и pipeline»](flow/build.md). Если нужен только скилл, достаточно его
первого шага.

## Из чего состоит flow {#parts}

| Часть | Где лежит | Что задаёт |
| --- | --- | --- |
| Скилл | `.harness/skills/<имя>/SKILL.md` | Знания и порядок действий для агента. |
| Роль | `.harness/roles/<имя>.md` | Кто выполняет стадию: режим, инструменты, обязательные ресурсы. |
| Назначение | `assignment_plans` в `.harness/orchestration.json` | Какой runtime и какая модель исполняют роль. |
| Ресурс | `resources` в `.harness/flows.json` | Откуда взять скилл, rule или агента. |
| Профиль | `profiles` в `.harness/flows.json` | Какие ресурсы видит агент на стадии. |
| Flow | `flows` в `.harness/flows.json` | Стадии и переходы между ними. |

В примере проект добавляет скилл с правилами HTTP API и отдельное ревью по этим правилам:

```text
developer → api-review → code-review → qa → approve → publish
    ↑           │             │         │       │
    └───────────┴─ замечания ─┴─────────┴───────┘
```

Здесь `approve` — гейт, на котором решение принимает человек, а остальные стадии выполняют роли.

## Что понадобится {#requirements}

- Harness 2.5.0 или новее. Версию установки обновляет [`harness update <repo>`](update.md).
- Capability `backend-orchestration`: она ставит роли и coordinator, который исполняет flow. Как её
  включить, описано на странице [«Включение и конфигурация»](orchestration/setup.md). Для одного
  скилла capability не нужна.

Команды на страницах раздела запускайте из корня проекта. Если CLI `harness` не установлен, замените
`harness` на `python3 <каталог harness>/harness/bin/harness.py`.

## Стадии, гейты и переходы {#flow}

Flow — это граф. Стадия `start` в нём первая, а поле `on` каждой стадии связывает её исход со следующей
стадией, с `end` (flow завершён) или с `halt` (flow остановлен). Стадий может быть не больше 64.

| Вид стадии | Кто решает | Исходы |
| --- | --- | --- |
| `role` | Роль выполняет работу, coordinator принимает решение по её отчёту | `completed` (обязателен), `changes_requested`, `blocked`, `failed` |
| `gate` с `human-approval` | Человек; `approval_policy: auto` этот гейт не проходит | `approved` (обязателен), `rejected` |
| `gate` с `review-gate` | Coordinator сводит отчёты ролей ревью по фиксированным правилам | `approved` (обязателен), `changes_requested`, `changes_requested_unslop`, `blocked` |

- Для обязательного исхода в `on` должен быть переход.
- Если для `blocked` нет перехода, flow сохраняет причину и ждёт решения человека. Любой другой исход
  без перехода останавливает flow.
- До каждой стадии должен вести путь от `start`.

Граф целиком, с ресурсами и профилями, показан в [шаге 4](flow/build.md#flow) руководства, а
`review-gate` описан вместе с [готовым frontend-flow](flow/ready-made.md#review-gate).

!!! warning "Проверки в своём flow выбираете вы"
    Harness не добавляет в ваш граф стадии `code-review` и `qa`: если их нет в `stages`, изменение
    дойдёт до `end` без них. Стадия с `"purpose": "publish"` публикует ветку; по её принятому отчёту
    [`/to-pull-requests`](../skills/to-pull-requests.md) находит проверенный commit.

## Отчёт и исход стадии {#outcomes}

Coordinator запускает стадии по одной, каждую новым worker. Без агента обходятся три стадии: `qa` и
`mutation-qa` исполняет команда `qa run`, а публикацию — команда `dispatch publish`, которой coordinator
сам отправляет ветку. Каждая стадия роли заканчивается структурированным отчётом, а переход определяет
решение по этому отчёту:

| Решение coordinator | Исход стадии |
| --- | --- |
| `accept`, `override-warning`, `accept-conditional` | `completed` |
| `retry` | `changes_requested`; если сам отчёт `blocked` или `failed`, повторяется та же стадия |
| `block` | `blocked` |
| `fail` | `failed` |

Особый случай — красный [QA](orchestration/qa.md), то есть отчёт роли `qa` с исходом `failed`. Если у
стадии есть переход `changes_requested`, `retry` идёт по нему, и в `builtin-backend` работа
возвращается разработчику. По тому же правилу `retry` возвращает красный отчёт `mutation-qa`:
[повторы этой стадии](flow/mutation-qa.md#retries) ограничены отдельно.

Если QA обошёл блокировку хука или инструмента, укажите `--reason-category block-bypass` и назовите
нарушение в `--note`. Такой отчёт не считается доказательством, поэтому `retry` повторяет QA при любом
исходе отчёта.

При [`approval_policy: auto`](../getting-started/settings/orchestration/policies.md#approval)
coordinator сам возвращает красный отчёт `qa` и `mutation-qa`. Он останавливается и ждёт человека, если:

- исчерпан `max_visits` целевой стадии;
- журнал упавшей проверки `qa` указывает на сбой окружения;
- QA нашёл дефект файлов проекта ещё при подготовке, до проверок кода;
- отчёт `qa` помечен `block-bypass`;
- отчёт `mutation-qa` имеет исход `blocked`, то есть фаза не дала оценки.

Что делать после остановки, описано на странице
[«Диагностика flow»](flow/troubleshooting.md#halts).

## Повторы и max_visits {#retries}

- Каждой стадии на цикле нужен `max_visits` от 1 до 100. Когда лимит исчерпан, flow останавливается.
- Стадии вне цикла `max_visits` нужен, только если к ней понадобится вернуться командой `batch rewind`:
  каждый откат расходует посещение, а без `max_visits` стадии доступно одно.
- Стадии, которые идут после цели отката, flow проходит заново. Доказательства стадий до неё остаются
  в силе.

## Что закрепляет batch {#pinned}

При создании batch закрепляет граф, роли и снимки ресурсов. Поэтому правки `flows.json`, ролей и
скиллов действуют только на новые batch, а уже созданные доходят до конца по закреплённому графу.

Batch, созданный до обновления harness, работает на закреплённой версии. Новые правила для красного QA
он получит после `batch resume-stop` или `batch rewind`.

## Куда идти дальше {#next}

### Скилл проекта {#skill}

Скилл — это каталог с файлом `SKILL.md` в `.harness/skills/`. Как его создать и зафиксировать хеши,
описывает [шаг 1](flow/build.md#skill).

### Роль проекта {#role}

Новая роль нужна, если стадию не может выполнить штатная. Поля и ограничения манифеста перечисляет
[шаг 2](flow/build.md#role).

### Назначение исполнителя {#assignment}

Runtime и модель роли задаёт `assignment_plans`. Пример назначения приведён в
[шаге 3](flow/build.md#assignment).

### Проверка до запуска {#validate}

`harness flows` проверяет весь файл и ничего не меняет. Команды проверки и пробное применение профиля
показывает [шаг 5](flow/build.md#validate).

### Запуск {#run}

Flow выбирает флаг `--flow` команды `batch create`, а без флага — `default_flow`. Полная команда и
решение на гейте `human-approval` показаны в [шаге 6](flow/build.md#run).

### Flow и мутационный QA {#mutation-qa}

Если в проекте включён мутационный QA, перед публикацией flow обязан пройти стадию `mutation-qa`. Куда
её поставить, объясняет страница [«Flow и мутационный QA»](flow/mutation-qa.md#stage).

### Готовый frontend-flow {#frontend}

Для UI-задач в поставке есть роли разработки, трёх независимых ревью и подготовки PR. Готовый файл
лежит в разделе [«Готовый frontend-flow»](flow/ready-made.md#frontend).

### Backend и frontend в одном проекте {#two-flows}

Проект может вести backend-тикеты по штатному pipeline, а frontend-тикеты по flow из файла. Настройку и
выбор flow по тикету описывает страница
[«Несколько flow в проекте»](flow/multiple.md#two-flows).

### Если что-то не работает {#troubleshooting}

Тексты ошибок и действия по каждой собраны в
[таблицах диагностики](flow/troubleshooting.md#config-errors).

## Смотрите также {#see-also}

- [Настройки проекта](../getting-started/settings/index.md#flows): правила всех полей `.harness/flows.json`.
- [Роли и транспорт](../getting-started/settings/orchestration/roles.md): как назначить роли runtime и модель.
- [/implement](implement.md): маршрут тикета, который исполняет flow.
- [Решения и повторы](orchestration/decisions.md): как coordinator решает по отчёту и когда останавливается.
- [Параллельная работа: git worktree](../agents/worktrees.md#worktree-resource-profile): как профиль ресурсов применяется к worktree.
- [Глоссарий](../reference/glossary.md): роль оркестрации, жизненный цикл batch и согласование dispatch.
