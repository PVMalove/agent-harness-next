# Диагностика flow

Ошибки [flow](../custom-flows.md) проявляются в трёх местах: при проверке файла, при создании batch и во
время работы. Начните с проверки файла, потому что она находит большинство ошибок до запуска.

## Проверка: harness flows {#check}

```bash
harness flows .
harness flows . --flow <имя>
harness health .
```

[`harness flows`](../../reference/cli.md#flows) проверяет `.harness/flows.json` целиком и печатает выбранный
flow. Если есть ошибки, команда перечисляет их все сразу и завершается с ненулевым кодом. Те же ошибки
показывает проверка `files.flows` в `harness health`. Без файла команда печатает
`{"source": "builtin"}`: действует штатный pipeline.

Команда не проверяет источники ресурсов и [стадию `mutation-qa`](mutation-qa.md#batch-create): эти ошибки
находит `batch create`. Если в файле есть ошибка, `batch create` отказывает. Исключений два: явный
`--flow builtin-backend` и batch вида `bugfix` не читают файл.

## Ошибки в файле, ролях и скиллах {#config-errors}

| Сообщение | Что сделать |
| --- | --- |
| `unknown role '<имя>'` | Проверьте файл `.harness/roles/<имя>.md` и поле `name`. Для штатных ролей нужна `backend-orchestration`. |
| `role stages need the role manifests of backend-orchestration` | Включите capability `backend-orchestration`: без неё в проекте нет штатных ролей. |
| `collides with built-in role '<имя>'` | Переименуйте роль проекта: имя штатной роли занять нельзя. |
| `role '<имя>' declares required_resources and requires a profile` | Укажите стадии `profile` с ресурсами из `required_resources`. |
| `role '<имя>' requires resource '…', which profile '…' does not include` | Добавьте ресурс в профиль стадии. |
| `stage on a cycle requires max_visits` | Задайте `max_visits` каждой стадии, в которую можно вернуться. |
| `unreachable stage` | Добавьте переход к стадии или удалите её. |
| `success outcome '…' requires a transition` | Добавьте переход `completed` для роли или `approved` для гейта. |
| `reserved built-in flow name 'builtin-backend'` | Назовите свой flow иначе. В `flows` это имя запрещено, а в `default_flow` его указать можно. |
| `default_flow: unknown flow '…'` | Укажите имя из `flows`. Если отклонено `builtin-backend`, обновите harness: версия 2.5.0 это значение не принимает. |
| `skips required review axis stage(s)` | Проведите путь исправления через все стадии ревью. [Правила frontend-flow](ready-made.md#frontend-rules) перечислены отдельно. |
| `every path to 'end' must pass through a 'human-approval' gate` | Поставьте гейт `human-approval` между `pr-preparation` и `end`. |
| `overlay skill has no file hashes` | Выполните `harness lock-project-skills .`. Если каталог `.harness/` указан в `.gitignore`, список хешей останется пустым. |

## Ошибки при создании batch {#batch-errors}

| Сообщение | Что сделать |
| --- | --- |
| `reaches publish stage '…' without an accepted mutation-qa` | Поставьте стадию [`mutation-qa`](mutation-qa.md#stage) на каждый путь к публикации, а к самой публикации ведите только её переход `completed`. Либо выключите политику мутаций. |
| `frontmatter name '…' differs from the link name '…'` | Приведите `name` в `SKILL.md` к имени каталога. |
| `flow '…' is requested, but .harness/flows.json does not exist` | Создайте файл с этим flow или уберите `--flow`. |
| `unknown flow '…' (defined: …)` | Передайте одно из перечисленных имён или `builtin-backend`. |
| `cannot pass --flow '…' with --kind bugfix` | Уберите `--flow`: [`/fix-bug`](../fix-bug.md) идёт по своему маршруту. |

## Запущенный flow остановился {#halts}

Текущую стадию, статус и причину остановки показывает поле `lifecycle.flow` в выводе команды:

```bash
python .harness/orchestration/coordinator.py --repo . recovery status --batch <batch-id>
```

| Сообщение или симптом | Что сделать |
| --- | --- |
| Flow ждёт с причиной `blocked` | Устраните причину и выполните `batch resume-stop --batch <id> --approved-by <имя> --approved-at <ISO-8601> --note "<что исправлено>"`. |
| QA упал из-за окружения, а у стадии `qa` есть переход `changes_requested` | Не используйте `retry`: он вернёт код разработчику. Исправьте окружение, затем выполните `batch decide --decision block` и `batch resume-stop`. Стадия `qa` без перехода `blocked` повторится на том же commit. Если batch на паузе, начните с `batch resume-stop`. |
| `max_visits_exhausted`, `flow.max_visits` или `visit budget exhausted` | Посещения стадии исчерпаны, поэтому ни `retry`, ни `batch rewind` на неё не вернут. Откатитесь к другой пройденной стадии, у которой посещения остались, либо закройте batch командой `batch abandon` и создайте новый. |
| `unmapped_outcome` или `terminal_halt` | Граф сам остановил flow: у исхода нет перехода или он ведёт в `halt`. `batch resume-stop` здесь отказывает. Вернитесь командой `batch rewind` к пройденной стадии с оставшимися посещениями или закройте batch. |
| `the mutation-qa retry budget is exhausted for this candidate` | Устраните причину из отчёта и вернитесь командой `batch rewind` к стадии, которая пишет код, либо закройте batch. Лимит описан в разделе [«Красный отчёт и повторы»](mutation-qa.md#retries). |
| `the batch froze no mutation policy` | Стадия `mutation-qa` есть в графе, а политика выключена. Удалите стадию или включите политику и создайте новый batch. |
| `PR confirmation gate requires --candidate-commit <full-sha>` | Передайте `batch gate` полный SHA; команда приведена в разделе [«Подтверждение PR»](ready-made.md#pr-confirm). |
| `pinned Modern Web Guidance CLI is not prepared` | Выполните команду подготовки из раздела [«Подготовка»](ready-made.md#frontend-setup). |
| Правка скилла не видна агенту | Запущенный batch использует закреплённый снимок. Создайте новый batch. |

Командам `batch rewind`, `batch abandon` и `batch decide` нужны `--approved-by` и `--approved-at`. Кроме
того, `batch rewind` требует `--to` и `--note`, а `batch abandon` — `--reason`.

## Как вернуться к штатному pipeline {#remove}

Удалите `.harness/flows.json`. Уже созданные batch дойдут до конца по закреплённому графу.

## Смотрите также {#see-also}

- [Настройки проекта](../../getting-started/settings/index.md#flows): правила полей, которые проверяет `harness flows`.
- [Решения и повторы](../orchestration/decisions.md): маршруты `retry` и список остановок `approval_policy: auto`.
- [Восстановление](../orchestration/recovery.md): `batch resume-stop`, `batch rewind` и удержание batch.
- [Диагностика и состояние](../orchestration/operations.md): как посмотреть состояние batch и закрыть тупиковый.
- [Troubleshooting](../troubleshooting.md): ошибки установки, hooks и окружения, не связанные с flow.
- [Остановка и RCA](../../concepts/error-stops.md): что агент сообщает, когда останавливается на ошибке.
