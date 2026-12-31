# CLI и конфигурация

Команды имеют вид `harness <command> <repo> [флаги]`. `<repo>` задаёт путь к целевому проекту, это
не обязательно текущий каталог. Harness не становится зависимостью проекта: он работает с
репозиторием по пути и копирует в него проверяемый снимок. Частые сценарии собраны на странице
[«Полезные команды»](../guides/commands.md).

## Команды

| Команда | Что делает | Пишет на диск |
| --- | --- | --- |
| `init` | Первая установка в проект без harness | да |
| `adopt` | Установка поверх проекта, где уже есть свои скиллы с теми же именами | да |
| `diff` | Сверяет проект с залоченным снимком | нет |
| `update` | Подтягивает новую версию capability; на ledger версии 3 с `--approved-by`, `--approved-at` и `--reason` выполняет `harness-runtime migrate` ([миграция на 2.0](../guides/upgrade-2-0.md)) | да |
| `registry` | Пересобирает реестр [скиллов](skills.md) проекта | да |
| `lock-project-skills` | Фиксирует хеши скиллов, которыми владеет сам проект | да |
| `fmea show` | Печатает запись [каталога FMEA](../concepts/fmea.md) по `title` или GUID из `.harness/fmea.db` клона harness; `<repo>` не принимает | нет |
| `standards index/search/eval/validate/lock-local/verify-local/rag-install/rag-runtime-install` | [Библиотека инженерных стандартов](../guides/standards-library.md): индекс, поиск, проверка каталога, локальные стандарты и установка векторного поиска | `index`, `lock-local`, `verify-local`, `rag-install`: да; `rag-runtime-install`: в Python, которым запущен harness; `search`, `eval`, `validate`: нет |
| `memory build/search/rebuild/sync/eval` | [Память проекта](../concepts/memory.md): локальный индекс и указатели на разрешённые источники | `build`, `rebuild`, `sync`: да; `search`: только обновляет индекс в основном checkout; `eval`: нет |
| `parsers status/install` | Парсеры [Repo Map](../concepts/repo-map.md): состояние bundle и установка языков | `install`: да; `status`: нет |
| `health` | Диагностика установки и окружения | только с `--fix` |
| `context-budget` | Оценка стартового контекста по runtime и профилям | нет |
| `flows` | Проверяет `.harness/flows.json` и печатает выбранный [flow](../guides/custom-flows.md); `--flow` важнее `default_flow` | нет |
| `workflow-overlays` | Проверяет `workflow_overlays` в `.harness/orchestration.json` и печатает итоговые слоты; `--manifest` подставляет набор из файла JSON или YAML | только с `--manifest` и `--apply` |
| `catalogs` | Печатает источники каталогов проекта, их режим доступа и пресеты; `--source` оставляет один источник | нет |
| `presets` | Показывает, какие файлы конфигурации изменит пресет команды; источник — файл `--manifest` или запись каталога `--catalog` с `--entry` | только с `--apply` |
| `runtime-events` | Записывает события из `.harness/runtime-events.json` в файлы [hooks](../concepts/hooks.md) выбранных runtime и не трогает чужие записи; `--list-adapters` печатает поддерживаемые runtime | да; с `--list-adapters` нет |
| `mcp` | Запускает через stdio [MCP-сервер](../concepts/mcp.md) с инструментами только для чтения: скиллы, установленные артефакты, Repo Map, [Context Package](../concepts/context.md) и принятый результат QA | нет |
| `ticket-status` | Переносит тикет спеки в колонку доски: заменяет его [метку](labels.md) `status::*` на GitHub, GitLab или в локальном трекере, если переход разрешён | только для локального трекера `.scratch/` |
| `list` | Список установленных скиллов | нет |
| `inventory` | Показывает происхождение и состояние скиллов, hooks, шаблонов и discovery-ссылок; `--json` печатает машиночитаемый отчёт | нет |
| `cleanup` | План и удаление одноразовых данных `.harness` и брошенных ресурсов контейнеров | только с `--apply`; `--mode hard` требует ещё `--confirm HARD` |
| `worktree-remove` | Удаляет управляемый [worktree](../concepts/worktrees.md), сохраняя ветку | да |
| `branch-delete` | Удаляет локальную ветку слитого тикета: ветка соответствует `branch_pattern`, не извлечена ни в одном worktree, а её вершина достижима из `refs/remotes/origin/*` или совпадает с head слитого PR/MR; при отказе называет невыполненное условие | да |
| `allow` | Показывает действие, которое остановил hook, и спрашивает, разрешить ли его один раз; `<code>` называет ответ hook. Отвечает только человек в своём терминале, `<repo>` не нужен | да, в каталоге состояния пользователя |
| `run` | Запускает ИИ (`codex`, `gemini`, `antigravity`, `grok`, `cursor`) в текущем проекте так, чтобы hooks проверяли и вызовы `git`, `gh`, `glab` внутри его скриптов ([call-guard](../hooks/call-guard.md)). Остальные аргументы получает ИИ, `<repo>` не нужен | нет |
| `worktree-venv` | Связывает `.harness/.venv` worktree задачи с venv основного checkout, если `uv.lock` и `pyproject.toml` совпадают | да |
| `worktree-skills` | Направляет ссылки `.claude/skills` и `.agents/skills` worktree пользователя на профиль `interactive` main checkout; `--clear` возвращает исходные ссылки | да, в worktree |
| `worktree-profile` | Даёт worktree отдельные управляемые ссылки ресурсов профиля из `.harness/flows.json` (`--profile`), возвращает полный набор (`--reset`) или завершает прерванное переключение (`--recover`) | да, в worktree |
| `resource-snapshots` | Показывает неизменяемые снимки ресурсов профилей worktree и тех, кто их удерживает; `--prune` удаляет снимки, которые никто не удерживает | только с `--prune` |
| `self-update` | Переводит клон harness, из которого запущен CLI, на последний коммит ветки `origin` (`--ref`, по умолчанию `origin/HEAD`); `<repo>` не принимает | да, в клоне harness |
| `uninstall` | План и полное удаление harness из проекта; изменённые файлы сохраняет в `.harness-uninstall-backup/` | только с `--apply --confirm UNINSTALL` |
| `console` | Интерактивная [консоль](../demo/index.md): TUI; с `--web` поднимает сервер | через выбранные команды |
| `console-server` | Запускает сервер консоли без интерактивной оболочки | нет |

## Какую команду выбрать

| | `init` | `adopt` |
| --- | --- | --- |
| Когда | В репозитории нет harness вообще | Под именами выбранной capability уже лежат свои скиллы |
| Требование | Падает, если снимок уже установлен | Не требует пустоты: сохраняет проектные скиллы вне capability |
| Конфликт с каталогами скиллов | Падает без обходного флага | `--replace-conflicts` заменяет только конфликтующие имена |

| | `diff` | `update` |
| --- | --- | --- |
| Пишет на диск | нет, только отчёт | да |
| Код выхода | `0` чисто, `1` есть расхождение | `0` при успехе, иначе ошибка |
| Локальные правки | показывает как расхождение и не трогает | без флага отказывается; `--force-managed-files` перезаписывает снимок, `--force` перезаписывает снимок и seed-файлы |

[Руководство по обновлению](../guides/update.md) описывает порядок обновления и флаги перезаписи.

Capability задаёт состав снимка. Сборки: `project-foundation`, `mattpocock-suite`,
`engineering-suite`, `backend-orchestration`. Без `--capability` ставится `project-foundation`.
`engineering-suite` расширяет `mattpocock-suite`, а `backend-orchestration` расширяет
`engineering-suite`.

Стандарты подключаются дополнительно: `standards-core` ставит общие правила и скилл `standards`,
`standards-python` и `standards-csharp` расширяют его правилами языка. Флаг `--capability` можно
повторять, поэтому стандарты ставятся вместе с выбранной сборкой.

## Конфигурация `.harness/project.json`

Контракт строгий: незнакомое поле считается ошибкой. Обязательны `language`, `base_branch`,
`branch_pattern` и `qa_gate_commands`, остальные поля необязательны. Каждое поле читает свой
потребитель. Значения и примеры — на странице [project.json](../getting-started/settings/project.md).

| Поле | Назначение |
| --- | --- |
| `$schema` | Ссылка на схему конфигурации проекта |
| `language` | Язык вывода (`ru` или `en`): отчёты code-review и шаблон тела PR |
| `base_branch` | Ветка выпуска: от неё создают integration-ветки эпиков; она же база для работы без эпика |
| `branch_pattern` | Регулярное выражение для имени issue-ветки |
| `qa_gate_commands` | Команды полного локального прогона качества |
| `shell` | Оболочка для `qa_gate_commands`: `bash` или `powershell` |
| `tracker` | Трекер проекта: `type` (`github`, `gitlab`, `local`), `host`, `project` |
| `ci_required_checks` | Имена CI-проверок, доказательство по которым принимается вместо локального QA |
| `test_paths` | Относительные glob-пути тестов: единственная зона записи [test-author](../getting-started/settings/test-author.md); без поля test-author выключен |
| `test_runner` | Команда изолированного запуска одного теста; вместе с `test_paths` нужна для test-author |
| `test_author` | Исполнитель короткого маршрута test-author: `runtime`, `model`, `effort` |
| `hook_policy` | Политика hooks: `profile` (`minimal`, `standard`, `strict`) и `escalations` |
| `story_points` | Шкала оценки и пороги маршрутизации `pipeline::fast` / `pipeline::full` |
| `memory` | Включение локальной памяти проекта |
| `memory_policy` | Разрешённые источники, redact-правила, порог и бюджет памяти |
| `pr_checklist` | До 32 однострочных вопросов проекта, на которые отвечает подготовка PR |
| `release` | Настройки [выпуска версии](../guides/release.md): файлы версии, changelog и каталог фрагментов |
| `standards_rag` | Локальный поиск по инженерным стандартам: включение, число результатов и пороги оценки |
| `quality_metrics` | Политики метрик качества; сейчас одно поле `mutation` — [мутационный QA](../guides/mutation-qa.md) |

Внутри `tracker` допустимы только `type`, `host` и `project`. Сертификаты, прокси и учётные данные
сюда не пишут: они остаются в личной конфигурации CLI трекера. Внутри `hook_policy` эскалации только
повышают профиль для путей и ролей; эскалацию слабее базового профиля валидатор отвергает.

## CI evidence

Поле `ci_required_checks` содержит уникальные непустые имена CI-проверок. Если все они прошли,
coordinator принимает доказательство от трекера вместо повторного полного локального QA. Пустое или
отсутствующее поле означает, что CI-доказательство не настроено и нужен локальный QA.

Записывайте в `ci_required_checks` полные проверки: `verify`, `rust` и другие задания, которые
`verify.yml` запускает для PR в `master`. Не записывайте туда `-light` имена. Задание `verify-light`
идёт только для PR в `integration/**`, и если пара требует полного QA, `collect-ci` отвечает на такую
проверку причиной `light_check`. Поле хранится в локальном `.harness/project.json`, который не
коммитится. Оператор задаёт его один раз, когда включает CI-доказательство, и описывает этот шаг в
тексте PR.

```bash
python3 .harness/orchestration/coordinator.py --repo . integration collect-ci \
  --pull-request 42 --record <record-id>
```

Команда собирает CI-доказательство для объединённого результата pull request. Она записывает только
завершённое доказательство: пройденное или проваленное. Если требуемый набор неполный, команда
ничего не пишет и сообщает `local_qa_required: true`. Тогда полный локальный прогон остаётся
обязательным: принять половину набора нельзя.

Следующий шаг по записи интеграции показывает команда:

```bash
python3 .harness/orchestration/coordinator.py --repo . integration next --ticket 42 --branch feature/issue-42-csv
```

## health

`harness health <repo>` без флагов ничего не меняет. Каждая проверка получает статус `ok`, `warn`,
`fail` или `skipped`. При `fail` команда печатает причину и команду исправления.

| Флаг | Что делает |
| --- | --- |
| без флагов | Файлы, каталоги, окружение и граф проекта |
| `--fix` | Создаёт недостающие каталоги `.harness`, пересобирает реестр скиллов, профили скиллов и индекс стандартов, добавляет отсутствующий блок `test_author` из плана developer. Вместе с `--online` создаёт недостающие метки трекера. Worktree не трогает |
| `--check <id>` | Вместе с `--fix` исправляет только указанную проверку; флаг можно повторять |
| `--hook <id>` | Объясняет один управляемый hook |
| `--online` | Добавляет проверки трекера: авторизация CLI, доступность remote, права и метки (до 10 с на проверку); без флага выполняется только локальная `tracker.project`, остальные проверки `tracker.*` пропускаются |
| `--json` | Машиночитаемый отчёт для скриптов и дашбордов |

Группа «Оркестрация» появляется только при установленной `backend-orchestration`. Она показывает
authority (`runtime-store`) и версию схемы, незавершённые batch, dispatch без активности и
неучтённые worktree. Что делать с её находками, описано в главе
[«Диагностика и состояние»](../guides/orchestration/operations.md).

## context-budget

`harness context-budget <repo>` печатает таблицу «источник — оценка токенов» для Claude Code и Codex:
файл инструкций (у Claude Code — `CLAUDE.md` с раскрытыми `@`-импортами, у Codex — `AGENTS.md`),
`.claude/rules/*.md`, метаданные скиллов и описания `.claude/agents/*.md`. Скилл со скрытым явным
вызовом считается как 0 в том runtime, где скрытие подтверждено. Таблица строится для полного набора
скиллов и, если задан `.harness/skill-profiles.json`, для профилей `interactive`, `worker.default` и
ролей; при `context_window_tokens` показывается доля окна. Профили описаны в
[настройках профилей скиллов](../getting-started/settings/skill-profiles.md).

Оценка — верхняя граница по калиброванному оценщику, его версия печатается в заголовке; это не биллинг
провайдера. Строка «вне проекта» показывает глобальный профиль пользователя (`~/.claude/CLAUDE.md`,
`~/.claude/skills`, `~/.agents/skills`) и в итог не входит. MCP не измеряется. `--json` выводит тот же
состав. Команда ничего не пишет и завершается с кодом 0 и при превышении бюджета; сравнение с бюджетом
показывает проверка `files.context_budget` в `harness health`.

## flows

`harness flows <repo> [--flow NAME]` проверяет [`.harness/flows.json`](../getting-started/settings/index.md#flows)
до любого запуска. Без файла команда печатает `{"source": "builtin"}`: действует встроенный
pipeline. С файлом она сначала проверяет его целиком, затем выбирает flow из `--flow`, а без флага —
`default_flow`, и печатает JSON с полями `flow`, `selected_by` (`explicit` или `default`), `start` и
`stages`. `--flow builtin-backend` показывает штатные стадии и файла не требует; если включён
[мутационный QA в flow](../guides/flow/mutation-qa.md), среди них есть `mutation-qa`.
Ошибка схемы, неизвестный flow или `--flow` с другим именем без файла завершают команду с ненулевым кодом
и списком всех найденных проблем. Команда ничего не пишет; тот же результат показывает проверка
`files.flows` в `harness health`. Типовые ошибки разобраны в
[диагностике flow](../guides/flow/troubleshooting.md).

## worktree-skills

`harness worktree-skills <repo> <worktree>` даёт worktree пользователя тот же набор скиллов, что и main
checkout: ссылки `.claude/skills` и `.agents/skills` worktree начинают указывать на
`<repo>/.harness/skill-profiles/<interactive>`. Отслеживаемой ссылке команда ставит `skip-worktree` в
индексе worktree, а отсутствующую создаёт, если Git её игнорирует, поэтому `git status` остаётся чистым.
Исходные цели ссылок и флаги индекса команда один раз записывает в git-каталог worktree, повторный
запуск ничего не меняет. `--clear` возвращает ссылки и вывод `git ls-files -v` к состоянию до команды.

Команда отказывает с кодом 1 и `remedy`, если worktree не зарегистрирован в `git worktree list`
репозитория `<repo>`, если каталога профиля нет (`harness health --fix <repo>` его собирает) или если
Git не отслеживает и не игнорирует путь ссылки. Без профиля `interactive` в
`.harness/skill-profiles.json` команда сообщает об этом, завершается с кодом 0 и ссылки не трогает.
SessionStart команду не запускает. Профиль сокращает стартовый контекст, но не ограничивает доступ:
агент по-прежнему может прочитать любой `SKILL.md`.

## worktree-profile

`harness worktree-profile <repo> <worktree> (--profile <имя> | --reset | --recover)` вручную
применяет к зарегистрированному worktree профиль ресурсов из `profiles` файла
`<repo>/.harness/flows.json`. Каждый ресурс получает отдельную управляемую ссылку: скилл — в
`.claude/skills` и `.agents/skills`, rule — в `.claude/rules`, agent — в `.claude/agents`; все четыре
корня становятся каталогами, поэтому пустой профиль оставляет их пустыми. Повторный запуск с тем же
профилем отвечает `unchanged`. `--reset` удаляет управляемые ссылки и возвращает корням исходное
состояние, `--recover` доводит прерванное переключение до прежнего или нового профиля.

Ссылки указывают не на источник, а на неизменяемый снимок ресурсов профиля в
`<repo>/.harness/.sandboxes/resource-snapshots/<id>/`, поэтому правка источника не меняет то, что
видит агент, пока профиль не применён заново. Повторное применение с изменённым источником создаёт
новый снимок и отвечает `applied`.

Ответ — JSON с полями `status` (`applied`, `unchanged`, `reset`, `not_applied`, `recovered` или
`refused`), `worktree`, `profile`, `snapshot` (id снимка) и `links`; поле `restored` перечисляет
повреждённый снимок, который команда восстановила из тех же байтов. Перед первой записью команда
валидирует весь `flows.json` и отказывает с кодом 1 и `remedy`, если профиль неизвестен, ресурс не
найден, локальный путь после разрешения ссылок выходит за пределы проекта, runtime не сможет загрузить
ресурс, два ресурса дают одно имя ссылки, скилл ссылается на соседний скилл вне профиля, Git-источник
недоступен или содержит submodule, символическую ссылку или Git LFS, имя будущей ссылки занято
записью пользователя, корень — чужая ссылка или ссылка worker-сессии, Git не игнорирует путь ссылки,
идёт другое переключение, к worktree применён `worktree-skills` или журнал прерванного переключения
принадлежит другому хосту. Подробности — в разделе
[«Профиль ресурсов в worktree»](../agents/worktrees.md#worktree-resource-profile).

Состояние профиля показывает проверка `files.worktree_profile` в `harness health`: `skipped` без
профиля, `ok` для исправного профиля, `warn` для записей пользователя в корнях профиля и `fail` для
повреждённого профиля, прерванного переключения или нечитаемого manifest. В worktree с профилем
`files.discovery_links` не требует ссылок `.claude/skills` и `.agents/skills`, а `harness init`,
`adopt` и `update` оставляют эти корни как есть.

## resource-snapshots

`harness resource-snapshots <repo> [--prune]` показывает снимки ресурсов профилей worktree из
`<repo>/.harness/.sandboxes/resource-snapshots/`. Ответ — JSON с полями `store` и `snapshots`: у
каждого снимка есть `id`, `status` (`ok`, `corrupted` или `missing`) и `holders` — worktree
(`worktree:<имя>`) и запуски (`run:<имя>`), которые его удерживают. Снимок удерживает применённый
профиль worktree, в том числе worktree с удалённым каталогом, журнал прерванного переключения и
закрепление запуска.

`--prune` удаляет снимки, которые никто не удерживает, и остатки прерванной сборки, а в ответ
добавляет поле `removed`. Если manifest, журнал или закрепление не читается, команда отказывает с
кодом 1 и `remedy` и ничего не удаляет. `harness cleanup` снимки не трогает.

## Память проекта

Сеть нужна только `memory sync`: она скачивает закрытые тикеты и PR из трекера. Остальные команды
работают офлайн.

```bash
python3 harness/bin/harness.py memory build /path/to/repository
python3 harness/bin/harness.py memory search /path/to/repository "правила ретраев"
python3 harness/bin/harness.py memory rebuild /path/to/repository
```

Поиск возвращает указатели на источник (заголовок, статус, путь и хеш), без текста документа.
Источник открывают, только если он нужен. Индекс производный: если его удалить, ничего не потеряется,
`rebuild` восстановит его с нуля. Без явного allowlist в `memory_policy` индекс остаётся пустым.
Источники, статусы ответа и `memory eval` описаны на странице
[«Память проекта»](../concepts/memory.md#commands).

## Каталог FMEA

`harness fmea show <title|id>` читает SQLite-файл `.harness/fmea.db`, собранный из
`harness/fmea/catalog.toml` в клоне harness, и печатает строку `FMEA: <guid> (<title>)` и поля
`mode`, `detection`, `recovery`, `test` и `residual_risk`. Файл не коммитится; если его нет, команда
отказывает и называет команду сборки.

```bash
python scripts/fmea_catalog.py db
python3 harness/bin/harness.py fmea show git-timeout
```

Формат каталога и правила записей описаны на странице [«Каталог FMEA»](../concepts/fmea.md).

## Repo Map

Repo Map строит граф проекта с помощью парсеров tree-sitter. `parsers status` показывает состояние
bundle парсеров. `parsers install --language <язык>` скачивает закреплённые wheels и собирает bundle;
языки: `python`, `typescript`, `javascript`, `go`, `java`, `csharp`, флаг можно повторять. Без
парсеров граф проекта работает в упрощённом режиме, и проверки показывают это отдельной строкой.
Влияние изменений молча не сужается. `parsers status --json` печатает машиночитаемый отчёт.

```bash
python3 harness/bin/harness.py parsers status /path/to/repository
python3 harness/bin/harness.py parsers install /path/to/repository --language python
```

## Coordinator

С `backend-orchestration` в проекте появляется `.harness/orchestration/coordinator.py`, CLI
[оркестрации](../backend-orchestration.md). Состояние оркестрации читают только через его команды;
команды с пометкой read-only ничего не меняют. Состояние хранит процесс `harness-runtime serve`: пока
он не запущен, команды оркестрации отказывают с `[runtime_unavailable]`.

| Группа | Назначение |
| --- | --- |
| `config` | Проверка и нормализация конфигурации оркестрации |
| `ledger` | Целостность аудиторской цепочки, блокировка, статус |
| `runtime` | Запрос к процессу runtime: рукопожатие и состояние |
| `pilot` | Запуск, состояние и остановка [Autopilot](../guides/orchestration/decisions.md#autopilot) |
| `saga` | Просмотр незавершённых [операций runtime](../guides/orchestration/recovery.md#saga); только чтение |
| `batch` | Жизненный цикл batch: план, approval, отчёты, решения |
| `dispatch` | Запуск, наблюдение и остановка ролей |
| `qa` | [Прогон QA](../guides/orchestration/qa.md) и его доказательства |
| `integration` | Запись интеграции, CI-доказательство, следующий шаг |
| `risk` | Оценка риска изменения |
| `context-package` | Регистрация детерминированного пакета контекста |
| `report` | Приём отчётов ролей (`report submit`) и шаги политики отчёта (`report complete`) |
| `recovery` | [Восстановление](../guides/orchestration/recovery.md): статус, перезагрузка, возобновление, исправление и прерывание остановленного batch |
| `worktree` | Создание и удаление worktree задачи, коммит, rebase и merge in-process writer через runtime, подготовка и проверка доступа сессии |

Порядок гейтов и работа с batch описаны в руководстве [`/implement`](../guides/implement.md).

## Console

`harness console <repo>` открывает интерактивную консоль: задачи, оркестрация, отчёты и
восстановление. Консоль в статусе beta. Ей нужен `uv`, а первый запуск скачивает зависимости, поэтому
нужен доступ к сети. Если `uv` нет в `PATH`, команда показывает отчёт `harness health`.

`--web` запускает сервер консоли или находит работающий, печатает URL с токеном и открывает
браузер; с `--no-open` браузер не открывается. Веб-версия работает с теми же данными, что и TUI.
Как менять настройки проекта из консоли, описано на странице
[«Настройка проекта в консоли»](../console-configuration.md).

## Смотрите также {#see-also}

- [Полезные команды](../guides/commands.md): что запускать каждый день и в каком порядке.
- [orchestration.json](../getting-started/settings/orchestration/index.md): конфигурация ролей, политик и доступа.
- [Память проекта](../concepts/memory.md): как настроить источники и читать ответ поиска.
- [Обновление](../guides/update.md): порядок `diff`, `update` и флаги перезаписи.
- [QA gate и Release Gate](../guides/qa-gate.md): когда CI-доказательство заменяет локальный прогон.
- [Troubleshooting](../guides/troubleshooting.md): что делать, если команда отказала.
