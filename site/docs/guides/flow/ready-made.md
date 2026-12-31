# Встроенные и готовые flow

Собирать граф с нуля необязательно. Harness содержит встроенный flow `builtin-backend`, который повторяет
штатный pipeline, и роли для UI-задач, из которых складывается готовый frontend-flow. Как устроены
стадии, исходы и лимиты, описано в [обзоре flow](../custom-flows.md).

## Встроенный flow builtin-backend {#builtin-backend}

`builtin-backend` не нужно описывать в `flows`: harness строит его граф сам. Flow доступен и без
`.harness/flows.json`:

```bash
harness flows . --flow builtin-backend
```

| Стадия | Роль | `completed` | `changes_requested` | `max_visits` |
| --- | --- | --- | --- | --- |
| `architect` | `architect` | `developer` | `architect` | 3 |
| `developer` | Writer batch, по умолчанию `developer` | `code-review` | `developer` | 1 + `max_developer_retries` |
| `code-review` | `code-review` | `qa` | `developer` | 1 + `max_developer_retries` |
| `qa` | `qa` | `publish` или `mutation-qa` | `developer` | 1 + `max_developer_retries` |
| `mutation-qa` | `mutation-qa` | `publish` | `developer` | 1 + `max_developer_retries` |
| `publish` | Тот же writer | `end` | — | Не задан |

- Стадия `mutation-qa` есть в графе, только если в проекте
  [включён мутационный QA](mutation-qa.md#when). Без него `qa` ведёт сразу на `publish`.
- Лимит посещений batch берёт из
  [`retry_policy.max_developer_retries`](../../getting-started/settings/orchestration/policies.md#retries).
  `harness flows` эту настройку не читает и всегда печатает граф для значения 3.
- Writer задаёт флаг `--writer-role` команды `batch create`. Кроме `developer` он принимает
  `database-migrations`, `messaging-integration` и `frontend-developer`.
- Переходов `blocked` и `failed` в графе нет: `blocked` ждёт решения человека, `failed` останавливает flow.

Чтобы batch шёл по этому графу, передайте `--flow builtin-backend` или запишите это имя в `default_flow`:
пример приведён на странице [«Несколько flow в проекте»](multiple.md#two-flows). Изменить встроенный граф
нельзя. Если нужны другие стадии, [соберите свой flow](build.md) под другим именем.

## Готовый frontend-flow {#frontend}

Готовый flow ведёт UI-задачу от разработки до публикации ветки:

```text
dev → review-standards → review-spec → review-unslop → review-gate → qa
          ↑                                                 │         │
          └────────── fix / fix-unslop ←── замечания ───────┴─────────┘

qa → pr-preparation → pr-confirm → publish
```

| Роль | Режим | Что делает |
| --- | --- | --- |
| `frontend-developer` | `write` | Пишет код по скиллу `modern-web-guidance` и исправляет замечания. Стадия `publish` тоже назначена этой роли, но ветку отправляет сам coordinator. |
| `review-standards` | `read-only` | Сверяет код с документированными стандартами проекта. |
| `review-spec` | `read-only` | Сверяет код с каждым критерием приёмки и ищет изменения вне разрешённых путей. |
| `review-unslop` | `read-only` | Оценивает качество интерфейса по скиллу `unslop`. |
| `qa` | `read-only` | Запускает проверки на одобренном коде в [чистом окружении](../orchestration/qa.md). |
| `pr-preparation` | `read-only` | Готовит заголовок, описание и целевую ветку PR. PR не открывает. |

### Подготовка {#frontend-setup}

1. Подготовьте закреплённый CLI Modern Web Guidance. Нужны Node.js 22 или новее и доступ к
   `registry.npmjs.org`:

    ```bash
    python .harness/adapters/modern_web_guidance.py prepare --repo .
    ```

    Команда скачивает версию, закреплённую в поставке, и сверяет её контрольные суммы. Без доступа к
    registry передайте заранее скачанный архив флагом `--tarball`. Если CLI не подготовлен или
    повреждён, coordinator не запускает `frontend-developer` и называет команду подготовки. Проверить
    установку можно командой `verify` с тем же `--repo`.

2. Проверьте назначения ролей в `assignment_plans`. Новый `.harness/orchestration.json` уже их содержит,
   а в более старый перенесите их из `.harness/orchestration.example.json`, как в
   [шаге 3](build.md#assignment) руководства. У профиля провайдера для `frontend-developer` должна быть
   возможность `frontend-development`.
3. Сохраните файл ниже как `.harness/flows.json` и проверьте его командой `harness flows .`.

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

Если создаёте batch вручную, передайте `batch create` и `batch preflight` флаг
`--writer-role frontend-developer`. [`/implement`](../implement.md) делает это сам.

### Правила ролей {#frontend-rules}

- `review-gate` требует хотя бы одну из трёх стадий ревью, а путь исправления должен снова пройти все
  ревью, которые есть в flow.
- Замечания `review-unslop` исправляет отдельная стадия со скиллом `unslop` в профиле. В профиле
  обычной разработки этого скилла быть не должно.
- От `pr-preparation` до `end` нельзя пройти в обход `human-approval`, а сама стадия не может иметь
  `"purpose": "publish"`.
- Стадии `qa` и `publish` обязательны, если вы открываете PR через
  [`/to-pull-requests`](../../skills/to-pull-requests.md): команда `integration prepare` ищет зелёный QA
  и принятый publish одного и того же commit.
- Красный QA возвращает код в `fix` и по решению `retry` (переход `changes_requested`), и по решению
  `fail` (переход `failed`).
- Если в проекте включён мутационный QA, поставьте стадию [`mutation-qa`](mutation-qa.md#stage) между `qa` и
  `pr-preparation`: переход `completed` у `qa` ведёт на `mutation-qa`, а у неё самой `completed` ведёт на
  `pr-preparation`, `changes_requested` — на `fix`. Без этой стадии `batch create` отказывает.

!!! note "Если файл создан по руководству 2.5.0"
    В том примере flow заканчивался на `pr-confirm`, поэтому ветка оставалась неопубликованной.
    Добавьте стадии `qa` и `publish` и замените два перехода: `approved` у `review-gate` на `qa`,
    `approved` у `pr-confirm` на `publish`. Новый граф действует на новые batch.

## Общий гейт ревью: batch review-gate {#review-gate}

`review-gate` сводит замечания всех ревью в одну задачу исправления, после которой ревью повторяются на
новом commit. Исход вычисляет coordinator по отчётам, поэтому передать его вручную нельзя:

| Что в отчётах | Исход |
| --- | --- |
| Предупреждений и блокирующих замечаний нет, все критерии приёмки выполнены | `approved` |
| Есть предупреждение, блокирующее замечание или невыполненный критерий | `changes_requested` |
| Замечания есть у `review-unslop`, и для них задан отдельный переход | `changes_requested_unslop` |
| Нет отчёта одного из ревью, отчёт относится к другому commit или сообщает о препятствии | `blocked` |

Если критерий требует команды, которую позже запустит `qa`, ревью отмечает его как непроверенный, и гейт
из-за этого не возвращает работу.

Для видимых UI-файлов `review-unslop` прикладывает визуальные свидетельства: снимок экрана или
результат проверки в браузере на том же commit. Если их нет или пропуск проверки не обоснован,
`review-gate` возвращает `blocked`.

При `approval_policy: auto` гейт вычисляет `batch auto-decide`. При другой политике запустите команду
сами:

```bash
python .harness/orchestration/coordinator.py --repo . batch review-gate \
  --batch <batch-id> --approved-by <имя> --approved-at <ISO-8601>
```

Человек может принять предупреждения флагом `--override-warning` с объяснением в `--note`. Блокирующие
замечания этот флаг не снимает.

## Подтверждение PR {#pr-confirm}

`pr-confirm` — гейт `human-approval` после `pr-preparation`, поэтому решение на нём привязывают к
commit. Команда `batch gate` требует полный SHA:

```bash
python .harness/orchestration/coordinator.py --repo . batch gate \
  --batch <batch-id> --outcome approved --candidate-commit <полный-sha> \
  --approved-by <имя> --approved-at <ISO-8601>
```

После подтверждения стадия `publish` публикует ветку. PR открывает человек; порядок описан на странице
[«Публикация и PR»](../orchestration/publish.md#pr-preparation-role).

## Смотрите также {#see-also}

- [Настройки проекта](../../getting-started/settings/index.md#flows): поля файла flow и источники ресурсов из Git.
- [Несколько flow в проекте](multiple.md): как вести backend-тикеты по `builtin-backend`, а UI-тикеты по готовому flow.
- [Публикация и PR](../orchestration/publish.md): данные `pr-preparation`, `batch pr-handoff` и открытие PR.
- [Code review](../code-review.md): оси Standards и Spec в штатном ревью.
- [/to-pull-requests](../../skills/to-pull-requests.md): как опубликованная ветка становится PR.
- [Диагностика flow](troubleshooting.md): ошибки файла и причины остановки.
