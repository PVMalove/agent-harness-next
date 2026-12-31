# install-and-update

## 1. Название и локализация
- **Английское название:** Hook installation and update (settings merge, settings of every AI, hooks.policy check)
- **Русский перевод / Суть:**

```text
Установка и обновление hooks: слияние управляемых записей файла настроек с записями пользователя, настройки каждого ИИ и проверка hooks.policy в harness health.
```
## 2. Полное описание
`harness init`, `harness adopt` и [`harness update`](../guides/update.md) для проектов с capability `engineering-suite` ставят скрипты `.claude/hooks/` и подключают их в файлах настроек runtime. Файл настроек общий у harness и пользователя. Поэтому команды не перезаписывают его целиком, а сливают в него управляемые записи шаблона и сохраняют всё остальное.

### Слияние по пути команды
- **Единица слияния.** Управляемая запись: handler, команда которого ссылается на скрипт `.claude/hooks/<имя>` из шаблона. Единицей слияния служит пара «событие и скрипт». Что считать управляемым, определяет путь команды, а не порядок и не номер записи в файле.
- **Что делает слияние.** Недостающую управляемую запись слияние добавляет. Устаревшую запись, которую harness записывал раньше, оно заменяет шаблонной. Запись пользователя, команда которой не ссылается на скрипт из шаблона, слияние не меняет и не удаляет.
- **Отпечатки.** Всё, что harness когда-либо записал, хранится как отпечатки (`managed_entries`) в записи интеграции `.harness/integrations.json`. По ним слияние отличает устаревшую управляемую запись от записи, которую изменил пользователь. Текст команд отпечатки не копируют.
- **Нет файла или нечитаемый файл.** Если файла нет, `harness` записывает байты шаблона. Если файл не читается как JSON-объект или у него неподходящая форма `hooks`, файл остаётся без изменений, а отчёт сообщает `cannot merge` с причиной.
- **Флаги заменяют слияние.** `--force-seed-file .claude/settings.local.json`, `--force-seed-files` и `--force` работают как раньше: файл целиком заменяется шаблоном, и записи пользователя в нём теряются. Перед заменой отличающегося файла прежние байты сохраняются в каталог бэкапа (см. «Baseline seed-файлов и группы update»). Слияние эти флаги не заменяет.
- **Переход со скриптов на единый вход.** До ядра `guard.sh` harness ставил по скрипту на правило. Первый `harness update` после этого заменяет каталог `.claude/hooks/` целиком, удаляет прежние скрипты и убирает их записи из настроек каждого ИИ (`retired` в отчёте). Прежние байты сохраняются в бэкапе, записи пользователя остаются. Открытые сессии ИИ после этого нужно перезапустить: они вызывают удалённые скрипты.

### Конфликт без перезаписи
Пользователь может изменить управляемую запись в том же событии: другая команда, другой matcher при том же скрипте, лишние поля handler. Слияние не знает, чьё изменение верно, и такую запись не перезаписывает. Запись, перенесённую на другое событие, слияние считает записью пользователя и не меняет, а шаблонную запись на своём событии добавляет заново, без конфликта. Изменённая запись в том же событии остаётся как есть. `harness` печатает предупреждение `[WARNING]`, перечисляет каждую запись строкой `hooks conflict: <файл>: <событие> [<matcher>] <скрипт>` и подсказывает команду `--force-seed-file <файл>`, которая после просмотра заменит файл шаблоном. Конфликтная запись не попадает в записанные отпечатки, поэтому повторный `update` сообщает о ней снова, пока владелец не решит, что с ней делать.

### Baseline seed-файлов и группы update
Seed-файлы: скрипты `.claude/hooks/`, rules, subagents, `.harness/instructions/`, `.harness/.gitignore`, `.gitignore` каталога scratch, `.harness/project.schema.json` и, если в проекте есть оркестрация, `.harness/orchestration.json`. `harness init`, `adopt` и `update` записывают sha256 каждого seed-файла, который записали или нашли равным шаблону, в необязательный ключ `seed_files` файла `.harness/harness.lock`: путь от корня проекта в POSIX-форме → sha256 hex в нижнем регистре или `null`. Файлы настроек ИИ и `.harness/project.json` в baseline не входят: настройки сливаются по записям, а `project.json` рендерится один раз. `schema` lock остаётся `1`. Lock без `seed_files` валиден и значит «baseline нет».

Обычный `harness update` делит существующие seed-файлы на группы:

- **текущий**: файл равен шаблону; запись baseline получает хэш шаблона;
- **устарел по версии**: файл равен хэшу baseline, а шаблон новее. `update` заменяет файл шаблоном без флага, делает бэкап и ставит в baseline хэш шаблона;
- **изменён локально**: у файла есть baseline (хэш или `null`), а файл не равен ни ему, ни шаблону. Файл и запись не меняются. Сюда же попадает файл hooks runtime, который отличается от шаблона;
- **без baseline**: записи нет, и файл не равен шаблону. Это установка до появления baseline; файл и lock не меняются.

Отсутствующий seed-файл `update` создаёт и записывает ему baseline. Вместо одного предупреждения `update` печатает до трёх блоков, пустой блок не печатается:

```text
[INFO] Заменены seed-файлы, прежние байты сохранены в бэкапе: .harness/.sandboxes/seed-backups/20261111T153000Z
  - .claude/rules/token-efficiency.md (устарел по версии)
[WARNING] Seed-файлы изменены локально и оставлены без изменений:
  - .claude/agents/test-author.md
    После просмотра: --force-seed-file .claude/agents/test-author.md
[WARNING] Seed-файлы без baseline в .harness/harness.lock отличаются от шаблона и оставлены без изменений:
  - .harness/instructions/git-workflow.md
  Записать baseline: harness update <repo> --record-seed-baseline
```

- **Бэкап.** Перед каждой перезаписью существующего seed-файла (замена устаревшего, `--force-seed-file`, `--force-seed-files`, `--force`) прежние байты копируются в `.harness/.sandboxes/seed-backups/<UTC-время>/<путь от корня проекта>`. Метка времени записана без `:` (например `20261111T153000Z`). Один запуск создаёт один каталог; если имя совпало, добавляется суффикс `-1`, `-2`. Каталог создаётся только при перезаписи, бит исполнения hook сохраняется. Если бэкап записать не удалось, файл не меняется, и команда завершается кодом `1`. Восстанавливать файлы из бэкапа и чистить старые каталоги команда не умеет.
- **`--record-seed-baseline`.** `harness update <repo> --record-seed-baseline` только дописывает `seed_files`. Каждый seed-файл без записи получает хэш шаблона, если файл равен шаблону, иначе `null`. Файлы на диске и существующие записи не меняются, снимок `files` не обновляется. С `--force`, `--force-managed-files`, `--force-seed-files` и `--force-seed-file` флаг не сочетается. Файл с `null`, который отличается от шаблона, следующий `update` считает изменённым локально. После просмотра его заменяет `--force-seed-file <путь>` с бэкапом и настоящим baseline.
- **`harness diff`.** `diff --json` сохраняет ключ `seed_differing` (объединение трёх групп, на нём работает экран обновления консоли) и добавляет `seed_outdated`, `seed_modified` и `seed_unbaselined`. Текстовый `diff` печатает группу рядом с путём (`seed_differing: <путь> (устарел по версии)`) и подсказку для группы.
- **Проверка `files.seed_baseline`.** [`harness health`](../guides/commands.md) даёт `fail`, если `seed_files` не объект, ключ не относительный POSIX-путь (абсолютный, с `..` или `\`) или значение не sha256 hex и не `null`. Если lock есть, а `seed_files` нет, проверка даёт `warn` с командой `harness update <repo> --record-seed-baseline`; иначе `ok`. Без lock или с повреждённым lock проверка пропускается, об этом сообщает `files.lock`. Проект без `engineering-suite` и `backend-orchestration` получает `skipped`. CLI и `health` проверяют формат по одним и тем же правилам. Неверный `seed_files` останавливает `update`, `adopt` и `diff` до записи файлов.

### Runtime rules и указатель для Codex
Обязательные правила проекта ставятся seed-копиями из `harness/project/rules/` в `.claude/rules/`: `karpathy-guidelines.md`, `token-efficiency.md`, `git-delivery.md` (бывший раздел 1 `.harness/instructions/git-workflow.md`) и `worktree-conventions.md` (обязательные пункты Conventions из `.harness/instructions/worktrees.md`). Загрузка зависит от runtime:

- **Claude Code** загружает `.claude/rules/*.md` автоматически; файл без frontmatter `paths:` действует всегда.
- **Codex** этот каталог не загружает, а правил по путям у него нет. Раздел Runtime в `AGENTS.md` требует в начале каждой сессии прочитать каждый файл `.claude/rules/`. Это явное чтение по указателю: harness не обещает для Codex автоматическую загрузку или enforcement этих правил.

Руководства, которые раньше ставились в `docs/agents/`, `update` переносит в `.harness/instructions/` вместе с правками проекта и baseline в lock. Если на новом месте уже есть другой файл с тем же именем, старая копия остаётся и `update` называет её; файлы, которые harness не ставит, тоже остаются. Пустой `docs/agents/` удаляется.

Старые разделы продолжают работать: в `.harness/instructions/git-workflow.md` раздел 1 стал указателем со списком имён правил, в `.harness/instructions/worktrees.md` три пункта Conventions заменил один пункт-указатель. Новые файлы правил `update` ставит и записывает им baseline. Если проект изменил `.harness/instructions/git-workflow.md` или `.harness/instructions/worktrees.md`, файл остаётся (группы «изменён локально» или «без baseline»), а `update` и текстовый `harness diff` добавляют под путём строку: `Источник правил переехал: … → .claude/rules/… — локальный текст старого раздела больше не грузится как правило; сверьте правку с новым файлом`. Формат `diff --json` не меняется.

Так же переехали процедуры: раздел Coordinator issue worktree из `.harness/instructions/worktrees.md` — в `.harness/skills/implement/references/issue-worktree.md`, разделы 6 и 7 `.harness/instructions/test-author.md` — в `.harness/skills/fast-implement/SKILL.md` и `.harness/orchestration/roles/references/developer-test-author.md`. Старые разделы остались указателями с прежними якорями. Неизменённые старые копии `update` заменяет с бэкапом («устарел по версии»). Изменённая проектом копия остаётся, а `update` и текстовый `harness diff` печатают под путём по строке на каждый переезд: `Источник процедуры переехал: <раздел> → <цель> — локальный текст старого раздела больше не читается как источник; сверьте правку с новым файлом`.

`AGENTS.md` и `CLAUDE.md` существующего проекта CLI не переписывает. Если активный текст `AGENTS.md` (без fenced code) не упоминает `.claude/rules`, `harness diff` и `harness update` печатают предложение вставить указатель (`seed_link_proposals` в `diff --json`). Если `AGENTS.md`, `CLAUDE.md` или изменённый проектом agent seed ссылается на переехавшие пути (`docs/agents/` теперь `.harness/instructions/`, контракт `.harness/instructions/technical-english.md` теперь правило `.claude/rules/technical-english.md`), предложение заменяет и эти ссылки; на один файл приходится один diff. Предложение применяется ручной правкой или `git apply` после просмотра.

### Идемпотентный update
Повторный `harness update` без изменений в проекте не меняет ни байта в файле настроек и в `.harness/integrations.json`, не дублирует управляемые записи и печатает отчёт по каждому файлу runtime:

```text
hooks merge: .claude/settings.local.json: added=0 replaced=0 current=<N> retired=0 user=<M> conflicts=0
hooks check: .claude/settings.local.json: critical wired 12/12
```

- `hooks merge`: итог слияния. Счётчики считают единицы «событие и скрипт»: `added` добавлены, `replaced` заменены шаблонными, `current` уже совпадали с шаблоном, `retired` — убранные записи прежних скриптов, `user` принадлежат пользователю, `conflicts` изменены в управляемых записях. При установке из шаблона строка имеет вид `installed from template`.
- `hooks conflict`: по одной строке на конфликт, после предупреждения.
- `hooks check`: сколько критических hooks подключено из общего числа и какие пропущены (`missing: <hook>`). Например, так бывает, когда конфликтная запись сменила matcher критического hook в том же событии и hook перестал покрывать свой инструмент.

### Файл effective policy hooks
После файлов hooks установка записывает `.harness/hook-policy.json`. Других писателей у файла нет: `harness health` его не пишет, а решения hooks, coordinator и Rust runtime его не читают.

- **Содержимое.** `schema` (1); `policy`: нормализованные профиль и эскалации ключа [`hook_policy`](../reference/hooks.md) из `.harness/project.json` (проект без ключа получает `standard` без эскалаций); `hook_policy_sha256`: digest раздела `policy`; `critical_guards`: hook_id критических строк матрицы; `hook_versions`: SHA-256 байтов каждого файла `.claude/hooks/`. Файл записан как JSON с отступом 2 и отсортированными ключами, в UTF-8 без BOM, строки заканчиваются LF.
- **Связь с brief.** `hook_policy_sha256` файла считается той же функцией и из того же ключа `hook_policy`, что и `hook_policy_sha256`, который закрепляет brief при `dispatch create`. Для одной конфигурации значения совпадают.
- **Отчёт и идемпотентность.** Команда печатает строку `hooks policy: .harness/hook-policy.json: written|unchanged hook_policy_sha256=<hex>`. Повторный `harness update` без изменения конфигурации файл не перезаписывает.
- **Ошибка.** Если `hook_policy` некорректен или `.harness/project.json` не читается, команда завершается кодом 2 с сообщением и подсказкой исправления; существующий файл остаётся прежним.
- **Lock и удаление.** Файл не входит в `harness.lock`, и `--force-seed-file` его не принимает. `harness uninstall` удаляет его вместе с `.harness/` без резервной копии, потому что следующая установка создаёт его заново.

### Настройки каждого ИИ
Файл настроек собирает адаптер ИИ из таблицы правил, шаблонов с перечнем скриптов нет. Все файлы вызывают один `guard.sh`, поэтому решения у всех ИИ одинаковые, и сливаются по одним правилам.

| ИИ | Файл | События |
| --- | --- | --- |
| Claude Code | `.claude/settings.local.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`, `SessionStart`, `SubagentStart`, `UserPromptSubmit`, `PreCompact` |
| Codex | `.codex/hooks.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`, `SessionStart`, `SubagentStart`, `UserPromptSubmit` |
| Gemini CLI | `.gemini/settings.json` | `BeforeTool`, `AfterTool`, `AfterAgent`, `SessionStart`, `BeforeAgent` |
| Antigravity | `.agents/hooks.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SessionStart`, `PreInvocation` |
| Grok Build, терминал `grok` | `.grok/hooks/agent-harness.json` | `PreToolUse`, `PostToolUse`, `Stop`, `SubagentStop`, `SessionStart`, `SubagentStart` |
| Grok Build, приложение (бывший Cursor) | `.cursor/hooks.json` | `preToolUse`, `postToolUse`, `stop`, `subagentStop`, `sessionStart` |

- **Правки патчем.** Codex, а с некоторыми моделями и `grok`, присылает правку как `apply_patch`. Правила извлекают из патча все пути, включая обе стороны переименования, и отвечают один раз на весь патч. Патч, который нельзя разобрать, критичные правила запрещают.
- **MCP и PowerShell.** Настройки отдают hook-у и вызовы MCP: `mcp__*` у Claude Code и Codex, `mcp_*` у Gemini CLI, `call_mcp_tool` и `mcp_*` у Antigravity, `<сервер>__<инструмент>` у `grok`. У Claude Code к ним добавлены инструменты `PowerShell` и `Monitor`. Приложение Grok Build полного списка инструментов не публикует, поэтому перед действием отдаёт hook-у любой из них.
- **Чтение и страницы.** Для [protect-secrets](protect-secrets.md) hook получает чтение и поиск по файлам и открытие страниц: `Read`, `Grep`, `WebFetch` и `WebSearch` у Claude Code, `read_file`, `read_many_files`, `grep_search`, `web_fetch` и `google_web_search` у Gemini CLI, `read_file` и `search_web` у Antigravity, `read_file`, `grep`, `web_fetch` и `web_search` у `grok`. Codex читает файлы командами оболочки, а свой поиск в интернете hooks не отдаёт.
- **Настройки в worktree.** `worktree create` копирует в новый worktree файлы настроек hooks всех ИИ, если Git их игнорирует. Worktree, созданный другой командой, проверяют hooks основного checkout, когда файл настроек в нём есть.
- **Чего нет у остальных ИИ.** `runtime-autostart`, `mark-qa-gate-passed` и `session-start` работают только в Claude Code. Событие после команды у остальных ИИ приходит и при ошибке, поэтому отметка QA по нему появилась бы и после упавшего прогона. Там её записывает навык `qa-gate` через `record-qa-gate-pass.sh`. Памятку о проекте каждый ИИ получает в те моменты, когда он это позволяет ([session-context](session-context.md)).
- **Доверие проекту.** Codex запускает hooks только после доверия слою `.codex/` и подтверждения записи по хэшу, остальные ИИ — после доверия каталогу проекта. Терминал `grok` о доверии может не спросить: до команды `/hooks-trust` или запуска с `--trust` он молча работает без hooks, и его действия никто не проверяет. Поэтому после установки посмотрите [`hooks.activity`](#hooks-activity): там названы ИИ, чьи hooks ещё ни разу не запускались. После `harness update`, который изменил файл настроек Codex, запись нужно подтвердить заново.
- **Grok Build и настройки Claude Code.** Терминал и приложение читают и hooks Claude Code. Терминал запускает одинаковую команду один раз, а приложение проверяет действие дважды. Решение от этого не меняется. Вторую проверку выключает настройка приложения **Agents → Third-Party Imports → Include Third-Party Plugins, Skills, and Other Configs**.
- **Свои hooks в `.cursor/hooks.json`.** Пишите их без вложенного списка `hooks`, как записи harness. Файл, в котором встретилась такая группа, приложение не читает целиком.
- **`grok` в Windows.** Терминал запускает hooks через PowerShell, а там `bash` — это WSL или его нет вовсе. Задайте переменную `GROK_SHELL=bash`, чтобы hooks работали в Git Bash. Без неё hook не запустится, и `grok` запретит все действия.

### Git-hooks репозитория {#git-hooks}
Настройки ИИ действуют только в его сессии. Чтобы защищённые ветки и секреты в коммите проверял сам Git, `harness init` и `harness update` ставят в `.git/hooks` основного checkout файлы `pre-commit`, `pre-merge-commit`, `commit-msg`, `pre-push` и `reference-transaction`; worktree пользуются тем же каталогом. Каждый файл вызывает hook с тем же именем из `.claude/hooks` ([block-direct-master](block-direct-master.md), [protect-secrets](protect-secrets.md)). В репозиторий эти файлы не попадают, поэтому каждый разработчик получает их со своим `harness update`.

- **Чужие hooks остаются.** Свой файл harness узнаёт по строке `# harness: Git-hook`, а занятое другим hook-ом имя не трогает. Если менеджер hooks переименовал файл harness в `<имя>.legacy`, как это делает pre-commit, проверка продолжает работать.
- **Свой `core.hooksPath`.** Если его задал проект (так делает husky), Git не читает `.git/hooks`, и harness ничего туда не ставит. Тогда добавьте вызов в hook проекта, например в `.husky/pre-commit`: `[ ! -x .claude/hooks/pre-commit ] || HARNESS_ONLY_CHECK=1 .claude/hooks/pre-commit "$@"`.
- **Проверка.** `hooks.policy` предупреждает, если файлов нет или они устарели, и называет занятые имена и `core.hooksPath` проекта.
- **Удаление.** `harness uninstall` убирает только свои файлы.

### Проверка hooks.policy в harness health
`harness health . --hook block-scratch-outside-docs-tasks --json` показывает источник и
установленный скрипт, события, фильтры и привязки по runtime. Поле `last_observation`
содержит последний локальный вердикт обработчика. В записи есть время, ИИ, событие, инструмент, код причины и признак запуска скрипта. Обработчик
сохраняет её в `.harness/.sandboxes/logs/` основного checkout, даже если hook сработал в
worktree задачи, без аргументов инструмента и путей затронутых файлов. Значение `null`
означает, что записи о выполнении нет. `stale: true` означает, что модуль правила удалён или у runtime
записи больше нет привязки hook к её событию. Подключение в конфигурации само по себе не
подтверждает запуск.

`harness health` содержит проверку `hooks.policy` для проектов с `engineering-suite` или `backend-orchestration`. Она показывает:

- **Профиль и источник.** `профиль standard (.harness/project.json)` или, если ключа `hook_policy` нет, `профиль standard (по умолчанию)`, плюс перечень эскалаций. Некорректный `hook_policy` даёт `fail`, потому что hooks тогда применяют `strict`.
- **Файлы.** Ядро, адаптеры и модули критичных правил должны существовать, а скрипты, которые запускают ИИ и Git, — иметь бит исполнения. Нарушение даёт `fail`, для модулей остальных правил — `warn`.
- **Выключатели.** Настройка проекта, которая выключает все hooks ИИ, даёт `fail` с именем файла и ключа: `disableAllHooks: true` в `.claude/settings*.json`, `hooks = false` в разделе `[features]` файла `.codex/config.toml`, `hooksConfig.enabled: false` в `.gemini/settings.json`, `enabled: false` блока `agent-harness-guards` в `.agents/hooks.json`. Уберите её сами: `harness update` чужую настройку не меняет. Настройки домашнего каталога и опции запуска проверка не видит.
- **Проводка.** `claude: критических hooks подключено 12/12`, у остальных ИИ `11/11`. Если настройки не отдают `guard.sh` действие, которое проверяет критичное правило, проверка даёт `fail` и называет событие, инструменты и правила: `<файл>: PreToolUse (Bash) не подключён к guard.sh, не работают критические hooks: …`. Отсутствующий файл настроек даёт `fail` для Claude Code и `warn` для остальных.
- **События, которых нет у runtime.** Строка `нет события или действия: <hook>` для каждого hook, о чьём событии или действии ИИ не сообщает. Если у критического hook нет проверки вне hook, это `warn` с пометкой `нет проверки вне hook`, а не молчаливый пропуск. Hook, у которого такая проверка есть, помечается её названием (`вне hook: …`).
- **Дрейф от шаблона.** Конфликты управляемых записей, записи для добавления или замены и файлы hooks, байты которых отличаются от шаблона. Если шаблонов проекта нет (автономный запуск пакета health), проверка сообщает `дрейф не проверен`.
- **Файл effective policy.** Если `.harness/hook-policy.json` нет, проверка даёт `warn` `.harness/hook-policy.json отсутствует: effective policy hooks не записана`. Если содержимое не разбирается как JSON или отличается от effective policy текущей конфигурации, проверка даёт `warn` `дрейф: .harness/hook-policy.json не совпадает с effective policy текущей конфигурации`. Сравнивается разобранный JSON, поэтому окончания строк CRLF дрейфом не считаются. Без шаблонов проекта проверка сверяет только наличие файла. При некорректном `hook_policy` сверка пропускается, потому что проверка уже даёт `fail`. Оба предупреждения исправляет `harness update`.

Проект, установленный сейчас, получает `ok`: каждый ИИ подключает все критичные правила, о действиях которых он сообщает, а у правил без события есть проверка вне hook. `harness update` исправляет недостающие файлы и записи. Изменённый файл после просмотра заменяет `--force-seed-file <путь>`, прежние байты сохраняются в `.harness/.sandboxes/seed-backups/<UTC-время>/`.

### Проверка hooks.activity в harness health {#hooks-activity}
Файлы и настройки могут быть на месте, а hooks — не отвечать: нет Python, повреждён модуль или ИИ не доверяет каталогу проекта. Поэтому рядом с `hooks.policy` работает `hooks.activity`. Она показывает:

- **Отвечают ли hooks.** Проверка берёт команду hook-а из настроек каждого ИИ и выполняет её в копии hooks во временном репозитории. Команду `gh pr merge 1` hook должен остановить, а `git status` — пропустить; сами команды не выполняются. Другой ответ даёт `fail` `hooks отвечают неверно: <ИИ> (…)`. Недостающий файл возвращает `harness update`, а изменённый он не трогает, поэтому проверка печатает готовую команду с `--force-seed-file <путь>` для каждого изменённого файла hooks.
- **Что hooks решили за 7 дней.** Сколько было решений, сколько действий остановлено, о скольких спросили человека и три самые частые причины. Числа взяты из [журнала решений](../reference/hooks.md#decision-journal). Если за эти дни решение не удалось записать, проверка даёт `warn` `журнал решений не записан …` с причиной.
- **Кто работает под защитой.** Дата последнего запуска hooks у каждого ИИ и строка `ещё ни разу не запускались: …`. Если вы работаете в названном ИИ, подтвердите в нём доверие к каталогу проекта.

```text
hooks отвечают: antigravity, claude, codex, cursor, gemini, grok (остановили «gh pr merge 1», пропустили «git status»); за 7 дней решений 412: остановлено 9, с вопросом человеку 2, с подсказкой 5; чаще всего остановлено: secret-access 4, dangerous-git 3, direct-commit 2; последний запуск: claude 2026-12-30, codex 2026-12-28; ещё ни разу не запускались: Antigravity, Grok Build (Cursor), Gemini CLI, Grok Build; если вы в них работаете, подтвердите в самом ИИ доверие к каталогу проекта
```

Проверка ничего не записывает в проект и его журнал.

## 3. Контракты
- **Вход (Input/Brief):** `harness init|adopt|update <repo> --capability engineering-suite`, `harness update <repo> --record-seed-baseline`, ключ `seed_files` в `.harness/harness.lock`, таблица правил `guard_rules.py` и адаптеры ИИ, записи интеграций `.harness/integrations.json`.
- **Выход (Output/Report):**
  - **Файлы:** файл настроек каждого ИИ с управляемыми записями и неизменёнными записями пользователя; запись интеграции каждого ИИ с отпечатками `managed_entries`; сгенерированный `.harness/hook-policy.json`; baseline `seed_files` в `.harness/harness.lock`; прежние байты перезаписанных seed-файлов в `.harness/.sandboxes/seed-backups/<UTC-время>/`.
  - **Отчёт:** строки `hooks merge`, `hooks conflict` и `hooks check` для каждого файла и строка `hooks policy`. Код возврата `0`, конфликт не делает команду неуспешной; некорректный `hook_policy` даёт код `2`. Блоки заменённых, изменённых локально и seed-файлов без baseline. Неудачный бэкап или неверный `seed_files` дают код `1`. `harness diff --json` с ключами `seed_differing`, `seed_outdated`, `seed_modified` и `seed_unbaselined`.
  - **Проверка:** записи `hooks.policy`, `hooks.activity` и `files.seed_baseline` в `harness health --json` со статусом `ok`, `warn`, `fail` или `skipped`.
## Источник

[harness.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/bin/harness.py), [hook_settings.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/hook_settings.py), [hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/checks/hooks.py), [hook_activity.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/checks/hook_activity.py), [hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/orchestration/hook_policy.py), [hook_catalog.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/health/hook_catalog.py)

## Смотрите также {#see-also}

- [Обновление Harness](../guides/update.md): порядок обновления проекта и работа с конфликтами.
- [Полезные команды](../guides/commands.md): как читать `harness health` и отвечать на запрос hook.
- [Политика и профили hooks](../reference/hooks.md): ключ `hook_policy` и журнал решений.
- [Обнаружение skills и профили](../runtime-discovery.md): где каждый ИИ ищет скиллы проекта.
- [Диагностика](../guides/troubleshooting.md): что делать, если hooks не отвечают.
