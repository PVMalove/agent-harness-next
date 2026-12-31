# Свои скиллы и pipeline

Руководство ведёт от одного скилла до запуска собственного [flow](../custom-flows.md): вы добавите скилл с
правилами HTTP API, роль, которая проверяет код по этим правилам, и pipeline с этой проверкой. Если нужен
только скилл, достаточно шага 1.

Для flow нужны harness 2.5.0 или новее и capability `backend-orchestration`; условия и способ запускать
команды без установленного CLI описаны в разделе [«Что понадобится»](../custom-flows.md#requirements).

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
добавьте скилл в нужный [профиль скиллов](../../getting-started/settings/skill-profiles.md) и выполните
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
[«Роли и транспорт»](../../getting-started/settings/orchestration/roles.md). Проверьте файл:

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
[«Профиль ресурсов в worktree»](../../agents/worktrees.md#worktree-resource-profile).

**Стадии и переходы.** Исходы каждого вида стадии перечислены в разделе
[«Стадии, гейты и переходы»](../custom-flows.md#flow), а когда нужен `max_visits` — в разделе
[«Повторы и max_visits»](../custom-flows.md#retries). В примере все замечания возвращают работу стадии
`developer`, поэтому почти все стадии лежат на цикле и имеют лимит. Если в проекте включён мутационный QA,
добавьте в граф [стадию `mutation-qa`](mutation-qa.md#stage).

## Шаг 5. Проверьте до запуска {#validate}

```bash
harness flows .
harness flows . --flow api
harness health .
```

[`harness flows`](../../reference/cli.md#flows) проверяет весь файл и печатает выбранный flow. Команда
ничего не меняет и перечисляет сразу все ошибки. Стадию `mutation-qa` в вашем графе она не требует: это
проверяет `batch create`. Источники ресурсов она не открывает; их проверяет подготовка профиля.
Посмотреть, что увидит агент, можно в отдельном worktree, в котором сейчас никто не работает:

```bash
harness worktree-profile . <worktree> --profile api-review
harness worktree-profile . <worktree> --reset
```

## Шаг 6. Запустите {#run}

Flow выбирают при создании batch флагом `--flow`. Остальные параметры те же, что у обычного batch
(см. [«Запуск и отчёты»](../orchestration/run.md)):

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
    `--flow builtin-backend` или укажите это имя в `default_flow`:
    [встроенный flow](ready-made.md#builtin-backend) повторяет штатный pipeline.
    [`/implement`](../implement.md) передаёт `--flow` сам; как он выбирает flow, описано в разделе
    [«Как тикет получает flow»](multiple.md#ticket-flow). Batch вида `bugfix`
    ([`/fix-bug`](../fix-bug.md)) идёт по своему маршруту и `default_flow` не использует.

При создании batch [закрепляет граф, роли и снимки ресурсов](../custom-flows.md#pinned), поэтому
последующие правки на него не действуют. Созданный batch утвердите командой `batch approve`. Дальше
coordinator запускает стадии по одной, а переход выбирает по
[решению о каждом отчёте](../custom-flows.md#outcomes).

На стадии `human-approval` flow ждёт человека при любой `approval_policy`:

```bash
python .harness/orchestration/coordinator.py --repo . batch gate \
  --batch <batch-id> --outcome approved \
  --approved-by <имя> --approved-at <ISO-8601>
```

Чтобы вернуть работу, передайте `--outcome rejected`: в примере этот исход ведёт к `developer`. Если batch
остановился, найдите причину на странице [«Диагностика flow»](troubleshooting.md#halts).

## Смотрите также {#see-also}

- [Настройки проекта](../../getting-started/settings/index.md#flows): правила всех полей `.harness/flows.json` и источников ресурсов.
- [Запуск и отчёты](../orchestration/run.md): остальные параметры batch, утверждение и отчёты стадий.
- [Встроенные и готовые flow](ready-made.md): граф `builtin-backend` и файл для UI-задач.
- [Скиллы и роли](../../skills/index.md): скиллы поставки, которые можно включить в профиль.
- [Параллельная работа: git worktree](../../agents/worktrees.md#worktree-resource-profile): ссылки и снимки, которые создаёт профиль ресурсов.
- [Hooks](../../reference/hooks.md): что hooks проверяют и блокируют в действиях агента.
