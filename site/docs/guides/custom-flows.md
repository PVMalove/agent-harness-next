# Свои скиллы и pipeline

С версии 2.5.0 проект может описать собственный pipeline: какие роли работают над задачей, в каком
порядке, с какими скиллами и где решение принимает человек. Такой pipeline называется **flow** и
хранится в файле `.harness/flows.json`. Если файла нет, работает штатный pipeline.

Руководство ведёт от одного скилла до запуска готового flow. Если нужен только скилл, достаточно
[шага 1](#skill).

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

## Что понадобится {#requirements}

- Harness 2.5.0 или новее. Версию установки обновляет `harness update <repo>`.
- Capability `backend-orchestration`: она ставит роли и coordinator, который исполняет flow. Как её
  включить, описано на странице [«Включение и конфигурация»](orchestration/setup.md). Для одного
  скилла capability не нужна.

Команды ниже запускайте из корня проекта. Если CLI `harness` не установлен, замените `harness` на
`python3 <каталог harness>/harness/bin/harness.py`.

## Шаг 1. Добавьте скилл {#skill}

Создайте каталог с именем скилла и файл `SKILL.md` в нём:

```markdown title=".harness/skills/api-guidelines/SKILL.md"
---
name: api-guidelines
description: Правила HTTP API проекта. Используй при изменении или ревью эндпоинтов.
---

# HTTP API проекта

- Ошибки возвращай в формате RFC 9457 (`application/problem+json`).
- Списки отдавай постранично, параметры — `limit` и `cursor`.
- Ломающее изменение ответа выпускай новой версией пути: `/v2/...`.
```

- `name` должен совпадать с именем каталога. Допустимы строчные латинские буквы, цифры, `-` и `_`.
- По `description` агент решает, когда применить скилл, поэтому назовите в нём и тему, и повод.
- Если скилл ссылается на другой скилл путём вида `../tdd/`, оба должны входить в один профиль.

Затем обновите реестр, зафиксируйте хеши и проверьте установку:

```bash
harness registry .
harness lock-project-skills .
harness health .
```

`lock-project-skills` записывает хеши в `.harness/overlays/project-local.lock`. После каждой правки
скилла запускайте команду снова. Она учитывает только файлы, которые Git не игнорирует: если каталог
`.harness/` указан в `.gitignore`, список хешей окажется пустым и `harness health` сообщит
`overlay skill has no file hashes`.

Скилл сразу доступен агенту: `.claude/skills` и `.agents/skills` ссылаются на `.harness/skills`.
`harness update` скиллы проекта не удаляет. Если в проекте есть `.harness/skill-profiles.json`,
добавьте скилл в нужный [профиль скиллов](../getting-started/settings/skill-profiles.md) и выполните
`harness update .`.

## Шаг 2. Опишите роль {#role}

Этот шаг нужен, если стадию должна выполнять новая роль. Для штатных `developer`, `code-review`, `qa`
и других ролей из `.harness/orchestration/roles/` его можно пропустить.

```markdown title=".harness/roles/api-reviewer.md"
---
name: api-reviewer
mode: read-only
tools:
  - Read
  - Grep
  - Glob
  - Bash
required_capabilities:
  - code-review
required_resources:
  - skill:api-guidelines
---

# API reviewer

Review the pinned `candidate_commit` against the `api-guidelines` skill. Do not modify files.
Report every violation with its file, line and the rule it breaks.
```

| Поле | Правило |
| --- | --- |
| `name` | Обязательно и равно имени файла. Имя штатной роли занять нельзя. |
| `mode` | Обязательно: `read-only` или `write`. |
| `tools` | Обязательный непустой список инструментов. Роль `read-only` не может объявить `Edit`, `Write` и другие инструменты записи. |
| `required_capabilities` | Необязательный список. Эти возможности должны быть у профиля провайдера, который назначен роли. |
| `required_resources` | Необязательный список вида `skill:<id>`, `rule:<id>` или `agent:<id>`. Стадии с такой ролью нужен профиль, в котором эти ресурсы есть. |
| `risk_triggers` | Необязательный список триггеров риска. |

Текст роли читает агент, поэтому его пишут по-английски, как и остальные инструкции для агентов.

!!! warning "Ограничения роли зависят от runtime"
    Не каждый runtime умеет запретить инструменты или запись. Например, при `transport: in-process`
    роль наследует права сессии coordinator, а Codex получает список `tools` только как инструкцию.
    Coordinator показывает неприменённые ограничения до запуска и записывает их в историю batch.

## Шаг 3. Назначьте исполнителя {#assignment}

Добавьте роль в `assignment_plans` файла `.harness/orchestration.json`, рядом с назначениями штатных
ролей:

```json
"api-reviewer": {
  "transport": "in-process",
  "default_runtime": "claude",
  "runtimes": {
    "claude": {
      "profiles": ["claude-profile"],
      "model": "<модель>",
      "effort": "high"
    }
  }
}
```

Модель проще всего взять из соседнего назначения `code-review`. Поля описаны на странице
[«Роли и транспорт»](../getting-started/settings/orchestration/roles.md). Проверьте файл:

```bash
python .harness/orchestration/coordinator.py --repo . config validate --json
```

## Шаг 4. Соберите pipeline {#flow}

Создайте `.harness/flows.json`:

```json title=".harness/flows.json"
{
  "$schema": "./flows.schema.json",
  "version": 1,
  "default_flow": "api",
  "resources": {
    "developer": {"kind": "skill", "source": {"type": "installed", "name": "developer"}},
    "tdd": {"kind": "skill", "source": {"type": "installed", "name": "tdd"}},
    "api-guidelines": {"kind": "skill", "source": {"type": "installed", "name": "api-guidelines"}}
  },
  "profiles": {
    "api-dev": {"resources": ["developer", "tdd", "api-guidelines"]},
    "api-review": {"resources": ["api-guidelines"]}
  },
  "flows": {
    "api": {
      "start": "developer",
      "stages": {
        "developer": {
          "kind": "role", "role": "developer", "profile": "api-dev", "max_visits": 4,
          "on": {"completed": "api-review", "changes_requested": "developer"}
        },
        "api-review": {
          "kind": "role", "role": "api-reviewer", "profile": "api-review", "max_visits": 4,
          "on": {"completed": "code-review", "changes_requested": "developer"}
        },
        "code-review": {
          "kind": "role", "role": "code-review", "max_visits": 4,
          "on": {"completed": "qa", "changes_requested": "developer"}
        },
        "qa": {
          "kind": "role", "role": "qa", "max_visits": 4,
          "on": {"completed": "approve", "changes_requested": "developer"}
        },
        "approve": {
          "kind": "gate", "gate": "human-approval", "max_visits": 4,
          "on": {"approved": "publish", "rejected": "developer"}
        },
        "publish": {
          "kind": "role", "role": "developer", "purpose": "publish",
          "on": {"completed": "end"}
        }
      }
    }
  }
}
```

**Ресурсы.** Скилл проекта подключают как `installed` по имени. Тип `local` принимает путь внутри
проекта, а `git` — внешний репозиторий, закреплённый полным ID коммита:

```json
"unslop": {
  "kind": "skill",
  "source": {
    "type": "git",
    "url": "https://github.com/heydamir/unslop",
    "commit": "7b01aa91a3f0074dadc00d6d4b3d098ab12dcbfd",
    "path": "skills/unslop"
  }
}
```

**Профили.** На стадии с профилем в worktree подключены только ресурсы этого профиля. Поэтому включите
в него всё, что нужно роли: например, `developer` работает со скиллами `developer` и `tdd`. Это
относится и к rules, и к агентам: если роли нужно правило из `.claude/rules`, добавьте его ресурсом
вида `rule`. Стадия без профиля видит полный набор.

Профиль управляет тем, что агент находит сам, но доступ к файлам не ограничивает. Для Claude Code
изоляция профиля пока не подтверждена; подробности — в разделе
[«Профиль ресурсов в worktree»](../agents/worktrees.md#worktree-resource-profile).

**Переходы.** Поле `on` связывает исход стадии со следующей стадией, с `end` (flow завершён) или с
`halt` (flow остановлен):

| Вид стадии | Исходы |
| --- | --- |
| `role` | `completed` (обязателен), `changes_requested`, `blocked`, `failed` |
| `gate` с `human-approval` | `approved` (обязателен), `rejected` |
| `gate` с `review-gate` | `approved` (обязателен), `changes_requested`, `changes_requested_unslop`, `blocked` |

- Если для `blocked` нет перехода, flow сохраняет причину и ждёт решения человека. Любой другой исход
  без перехода останавливает flow.
- Каждой стадии на цикле нужен `max_visits` от 1 до 100. Когда лимит исчерпан, flow останавливается.
- Стадии вне цикла `max_visits` нужен, только если к ней понадобится вернуться командой `batch rewind`:
  каждый откат расходует посещение, а без `max_visits` стадии доступно одно. Стадии, которые идут после
  цели отката, flow проходит заново. Доказательства стадий до неё остаются в силе.
- До каждой стадии должен вести путь от `start`.

!!! warning "Проверки в своём flow выбираете вы"
    Harness не добавляет в ваш граф стадии `code-review` и `qa`: если их нет в `stages`, изменение
    дойдёт до `end` без них. Стадия с `"purpose": "publish"` публикует ветку; по её принятому отчёту
    `/to-pull-requests` находит проверенный commit.

### Flow и мутационный QA {#mutation-qa}

Если в проекте включён [мутационный QA](../getting-started/settings/project.md#qa-quality_metricsmutation),
публикация ждёт принятый отчёт роли `mutation-qa` и во flow. Harness не добавляет эту стадию в ваш граф,
поэтому поставьте её сами между `qa` и стадией с `"purpose": "publish"`:

```json
"mutation-qa": {
  "kind": "role",
  "role": "mutation-qa",
  "max_visits": 3,
  "on": {"completed": "publish", "changes_requested": "developer"}
}
```

Стадия нужна на каждом пути, по которому новый код доходит до публикации, в том числе после повторного
исправления. К публикации может вести только её переход `completed`: красный отчёт публикацию не
открывает, даже если его одобрил человек на `human-approval`. Если хотя бы один путь нарушает это правило,
`batch create` отказывает и называет стадию публикации. Порядок `qa` и `mutation-qa` он не проверяет, а
фаза запускается только после принятого `qa` того же кода.

Flow без стадии публикации и проект с `mode: off` этого не требуют. В `builtin-backend` стадия появляется
сама, когда политика включена.

## Шаг 5. Проверьте до запуска {#validate}

```bash
harness flows .
harness flows . --flow api
harness health .
```

`harness flows` проверяет весь файл и печатает выбранный flow. Команда ничего не меняет и перечисляет
сразу все ошибки. [Стадию `mutation-qa`](#mutation-qa) в вашем графе она не требует: это проверяет
`batch create`. Источники ресурсов она не открывает; их проверяет подготовка профиля. Посмотреть,
что увидит агент, можно в отдельном worktree, в котором сейчас никто не работает:

```bash
harness worktree-profile . <worktree> --profile api-review
harness worktree-profile . <worktree> --reset
```

## Шаг 6. Запустите {#run}

Flow выбирают при создании batch флагом `--flow`. Остальные параметры те же, что у обычного batch
(см. [«Запуск и отчёты»](orchestration/run.md)):

```bash
python .harness/orchestration/coordinator.py --repo . batch create \
  --flow api \
  --ticket "#123" --branch "feature/issue-123-orders-api" --worktree "<абсолютный путь>" \
  --goal "Add cursor pagination to the orders endpoint" \
  --definition-of-done "GET /orders returns a next cursor" \
  --prohibited-change "Do not change other endpoints" \
  --allowed-path "src/orders/**" --allowed-path "tests/orders/**" \
  --expected-file "src/orders/api.py" --expected-service "orders" --expected-changed-lines 120
```

!!! note "После появления файла меняется поведение по умолчанию"
    Без `--flow` новый batch берёт `default_flow`, если `.harness/flows.json` существует. Чтобы пройти
    штатные стадии `architect → developer → code-review → qa → publish`, передайте
    `--flow builtin-backend` или укажите это имя в `default_flow`. При включённом мутационном QA между
    `qa` и `publish` идёт ещё `mutation-qa`. `/implement` передаёт `--flow` сам: как он выбирает flow,
    описано в разделе [«Backend и frontend в одном проекте»](#two-flows). Batch вида `bugfix` (`/fix-bug`) идёт по своему
    маршруту и `default_flow` не использует.

При создании batch закрепляет граф, роли и снимки ресурсов. Правки `flows.json`, ролей и скиллов
действуют только на новые batch.

Дальше coordinator запускает стадии по одной, каждую новым worker. Решение по отчёту определяет
переход:

| Решение coordinator | Исход стадии |
| --- | --- |
| `accept`, `override-warning`, `accept-conditional` | `completed` |
| `retry` | `changes_requested`; если сам отчёт `blocked` или `failed`, повторяется та же стадия |
| `block` | `blocked` |
| `fail` | `failed` |

Исключение — красный QA, то есть отчёт роли `qa` с исходом `failed`. Если у стадии есть переход
`changes_requested`, `retry` идёт по нему, и в `builtin-backend` работа возвращается разработчику.

Так же `retry` возвращает отчёт `mutation-qa` с исходом `failed`: тесты не поймали достаточно мутантов, и
повтор на том же коде дал бы тот же результат. Повторов `mutation-qa` на одном коде не больше, чем задаёт
[`operations.mutation_qa.max_infrastructure_retries`](../getting-started/settings/orchestration/access.md#mutation-qa).

Если QA обошёл блокировку хука или инструмента, укажите `--reason-category block-bypass` и назовите
нарушение в `--note`. Такой отчёт не считается доказательством, поэтому `retry` повторяет QA при любом
исходе отчёта.

При `approval_policy: auto` coordinator сам возвращает красный отчёт `qa` и `mutation-qa`. Он
останавливается и ждёт человека, если:

- исчерпан `max_visits` целевой стадии;
- журнал упавшей проверки `qa` указывает на сбой окружения;
- QA нашёл дефект файлов проекта ещё при подготовке, до проверок кода;
- отчёт `qa` помечен `block-bypass`;
- отчёт `mutation-qa` имеет исход `blocked`, то есть фаза не дала оценки.

Что делать после остановки, описано в разделе [«Если что-то не работает»](#troubleshooting). Batch,
созданный до обновления harness, работает на закреплённой версии. Новые правила для красного QA он
получит после `batch resume-stop` или `batch rewind`.

На стадии `human-approval` flow ждёт человека при любой `approval_policy`:

```bash
python .harness/orchestration/coordinator.py --repo . batch gate \
  --batch <batch-id> --outcome approved \
  --approved-by <имя> --approved-at <ISO-8601>
```

## Готовый frontend-flow {#frontend}

В поставке есть роли для UI-задач: `frontend-developer`, три независимых ревью (`review-standards`,
`review-spec`, `review-unslop`) и `pr-preparation`. Их связывает `review-gate`: он сводит замечания
трёх ревью в одну задачу исправления, после которой все ревью повторяются. Одобренный код проверяет
`qa`, затем вы подтверждаете PR, и стадия `publish` публикует ветку.

Перед первым запуском подготовьте закреплённый CLI Modern Web Guidance. Нужны Node.js 22 или новее и
доступ к `registry.npmjs.org`:

```bash
python .harness/adapters/modern_web_guidance.py prepare --repo .
```

??? example "Полный `.harness/flows.json` для frontend"

    ```json
    {
      "$schema": "./flows.schema.json",
      "version": 1,
      "default_flow": "frontend",
      "resources": {
        "modern-web-guidance": {
          "kind": "skill",
          "source": {
            "type": "git",
            "url": "https://github.com/GoogleChrome/modern-web-guidance",
            "commit": "f86bda736bdb4cf7391e097b74adb0c2c8b700d0",
            "path": "skills/modern-web-guidance"
          }
        },
        "unslop": {
          "kind": "skill",
          "source": {
            "type": "git",
            "url": "https://github.com/heydamir/unslop",
            "commit": "7b01aa91a3f0074dadc00d6d4b3d098ab12dcbfd",
            "path": "skills/unslop"
          }
        }
      },
      "profiles": {
        "frontend-dev": {"resources": ["modern-web-guidance"]},
        "unslop-review": {"resources": ["unslop"]},
        "unslop-fix": {"resources": ["modern-web-guidance", "unslop"]}
      },
      "flows": {
        "frontend": {
          "start": "dev",
          "stages": {
            "dev": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "max_visits": 3, "on": {"completed": "review-standards", "changes_requested": "dev"}
            },
            "review-standards": {
              "kind": "role", "role": "review-standards",
              "max_visits": 4, "on": {"completed": "review-spec"}
            },
            "review-spec": {
              "kind": "role", "role": "review-spec",
              "max_visits": 4, "on": {"completed": "review-unslop"}
            },
            "review-unslop": {
              "kind": "role", "role": "review-unslop", "profile": "unslop-review",
              "max_visits": 4, "on": {"completed": "review-gate"}
            },
            "review-gate": {
              "kind": "gate", "gate": "review-gate", "max_visits": 4,
              "on": {
                "approved": "qa",
                "changes_requested": "fix",
                "changes_requested_unslop": "fix-unslop"
              }
            },
            "fix": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "max_visits": 3, "on": {"completed": "review-standards"}
            },
            "fix-unslop": {
              "kind": "role", "role": "frontend-developer", "profile": "unslop-fix",
              "max_visits": 3, "on": {"completed": "review-standards"}
            },
            "qa": {
              "kind": "role", "role": "qa", "max_visits": 4,
              "on": {"completed": "pr-preparation", "changes_requested": "fix", "failed": "fix"}
            },
            "pr-preparation": {
              "kind": "role", "role": "pr-preparation",
              "max_visits": 3, "on": {"completed": "pr-confirm"}
            },
            "pr-confirm": {
              "kind": "gate", "gate": "human-approval",
              "max_visits": 3, "on": {"approved": "publish", "rejected": "halt"}
            },
            "publish": {
              "kind": "role", "role": "frontend-developer", "profile": "frontend-dev",
              "purpose": "publish", "on": {"completed": "end"}
            }
          }
        }
      }
    }
    ```

Для ролей этого flow действуют дополнительные правила:

- `review-gate` требует хотя бы одну из трёх стадий ревью, а путь исправления должен снова пройти все
  ревью, которые есть в flow.
- Замечания `review-unslop` исправляет отдельная стадия со скиллом `unslop` в профиле. В профиле
  обычной разработки этого скилла быть не должно.
- От `pr-preparation` до `end` нельзя пройти в обход `human-approval`. PR открывает человек; порядок
  описан на странице [«Публикация и PR»](orchestration/publish.md#pr-preparation-role).
- Стадии `qa` и `publish` обязательны, если вы открываете PR через `/to-pull-requests`: команда
  `integration prepare` ищет зелёный QA и принятый publish одного и того же commit.
- Красный QA возвращает код в `fix` и по решению `retry` (переход `changes_requested`), и по решению
  `fail` (переход `failed`).
- Если в проекте включён мутационный QA, поставьте стадию [`mutation-qa`](#mutation-qa) между `qa` и
  `pr-preparation`: переход `completed` у `qa` ведёт на `mutation-qa`, а у неё самой `completed` ведёт на
  `pr-preparation`, `changes_requested` — на `fix`. Без этой стадии `batch create` отказывает.

!!! note "Если файл создан по руководству 2.5.0"
    В том примере flow заканчивался на `pr-confirm`, поэтому ветка оставалась неопубликованной.
    Добавьте стадии `qa` и `publish` и замените два перехода: `approved` у `review-gate` на `qa`,
    `approved` у `pr-confirm` на `publish`. Новый граф действует на новые batch.

## Backend и frontend в одном проекте {#two-flows}

Проект может вести backend-тикеты по штатному pipeline, а frontend-тикеты по flow из файла. Для этого
возьмите файл из раздела [«Готовый frontend-flow»](#frontend) и замените в нём одну строку:

```diff
   "version": 1,
-  "default_flow": "frontend",
+  "default_flow": "builtin-backend",
```

Теперь проекту доступны два flow:

| Flow | Где описан | Для каких тикетов |
| --- | --- | --- |
| `builtin-backend` | Встроен в harness, в `flows` его не добавляют | Backend; batch без `--flow` тоже идёт по нему |
| `frontend` | `flows` в `.harness/flows.json` | UI |

Harness 2.5.0 отклоняет такой `default_flow`, поэтому нужна более новая версия. Ролям frontend-flow
нужны назначения в `assignment_plans`, как в [шаге 3](#assignment). Проверьте оба flow:

```bash
harness flows .
harness flows . --flow frontend
```

Первая команда печатает `"flow": "builtin-backend"` и `"selected_by": "default"`, вторая — стадии
frontend-flow.

### Как тикет получает flow

`/to-tickets` предлагает flow для каждого `afk`-тикета и называет причину, а вы утверждаете выбор
вместе с планом. В опубликованном тикете flow записан отдельным разделом:

```markdown
## Flow
frontend
```

В локальном трекере это строка `**Flow:** frontend`. В тикет, созданный раньше или вручную, добавьте
раздел сами. `/implement` читает его, до создания batch показывает flow, причину выбора и стадии и
передаёт `--flow` в `batch create`.

`/implement` останавливается и спрашивает вас, если:

- раздела `## Flow` нет, а `default_flow` равен `builtin-backend`;
- в тикете названо несколько flow;
- пути тикета относятся к разным flow, например к backend и frontend, даже если в тикете назван один.
  Такой тикет лучше разделить через `/to-tickets`: один batch проходит только один flow;
- пути тикета не подходят выбранному flow, например тикет с backend-файлами называет `frontend`.

Если раздела нет, а `default_flow` называет flow из файла, `/implement` берёт `default_flow`.

Flow исполняет только `/implement`, то есть тикет с меткой `pipeline::full`. `/fast-implement` раздел
`## Flow` не читает.

Batch с разными flow могут работать одновременно, каждый в своём worktree. Для этого задайте
`concurrency_budget` не меньше 2 в `.harness/orchestration.json`: по умолчанию он равен 1. Профиль
ресурсов применяется к одному worktree и не виден в другом.

## Если что-то не работает {#troubleshooting}

| Сообщение или симптом | Что сделать |
| --- | --- |
| `unknown role '<имя>'` | Проверьте файл `.harness/roles/<имя>.md` и поле `name`. Для штатных ролей нужна `backend-orchestration`. |
| `role '<имя>' declares required_resources and requires a profile` | Укажите стадии `profile` с ресурсами из `required_resources`. |
| `stage on a cycle requires max_visits` | Задайте `max_visits` каждой стадии, в которую можно вернуться. |
| `unreachable stage` | Добавьте переход к стадии или удалите её. |
| `success outcome '…' requires a transition` | Добавьте переход `completed` для роли или `approved` для gate. |
| `reserved built-in flow name 'builtin-backend'` | Назовите свой flow иначе. В `flows` это имя запрещено, а в `default_flow` его указать можно. |
| `reaches publish stage '…' without an accepted mutation-qa` | Поставьте стадию [`mutation-qa`](#mutation-qa) на каждый путь к публикации, а к самой публикации ведите только её переход `completed`. Либо выключите политику мутаций. |
| `frontmatter name '…' differs from the link name '…'` | Приведите `name` в `SKILL.md` к имени каталога. |
| Правка скилла не видна агенту | Запущенный batch использует закреплённый снимок. Создайте новый batch. |
| Flow ждёт с причиной `blocked` | Устраните причину и выполните `batch resume-stop --batch <id> --approved-by <имя> --approved-at <ISO-8601> --note "<что исправлено>"`. |
| QA упал из-за окружения, а у стадии `qa` есть переход `changes_requested` | Не используйте `retry`: он вернёт код разработчику. Исправьте окружение, затем выполните `batch decide --decision block` и `batch resume-stop`. Стадия `qa` без перехода `blocked` повторится на том же commit. Если batch на паузе, начните с `batch resume-stop`. |
| `max_visits_exhausted`, `flow.max_visits` или `visit budget exhausted` | Визиты стадии исчерпаны, поэтому ни `retry`, ни `batch rewind` на неё не вернут. Закройте batch командой `batch abandon` и создайте новый. |

Чтобы вернуться к штатному pipeline, удалите `.harness/flows.json`. Уже созданные batch дойдут до
конца по закреплённому графу.

## Что почитать дальше {#next}

- [Все поля `.harness/flows.json`](../getting-started/settings/index.md#flows)
- [Профиль ресурсов и снимки в worktree](../agents/worktrees.md#worktree-resource-profile)
- [Команда `harness flows`](../reference/cli.md#flows)
- [Решения и повторы](orchestration/decisions.md)
