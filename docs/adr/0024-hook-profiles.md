# Профили runtime hooks: minimal, standard, strict

**Статус: ACCEPTED (2026-10-20).** Эпик #784, ADR 0021, ADR 0023, ADR 0026. Профиль управляет
поведенческой политикой hooks: предупреждениями, повторными проверками и fail-closed на границах
высокого риска. Он не управляет правами sandbox, native approval и изоляцией ОС, и ни один профиль
не ослабляет критические guard-ы.

## Контекст системы

Hooks одного набора скриптов ставятся в каждый coding runtime проекта. Блокирующие hooks защищают
границы высокого риска, а поведенческие подсказывают роли следующий шаг. Проектам нужна разная
строгость поведенческой части, но критические guard-ы не должны зависеть от настроек. Поэтому
строгость задаёт профиль, а набор критических guard-ов одинаков во всех профилях.

## Действующий контракт

### 1. Конфигурация

- `.harness/project.json` получает необязательный ключ `hook_policy`:
  `{profile: minimal|standard|strict, escalations: [{paths, roles, profile}]}`. Схема
  `harness/project/project.schema.json` и `validate_project_json` меняются вместе, как требует
  AGENTS.md.
- Без ключа действует `standard`. Новый проект через `start-project` и `integrate-project`
  получает `standard` явно.
- `escalations` только повышают профиль для путей или ролей; понижение отвергается валидатором.
  Порядок: базовый профиль → самая строгая подходящая эскалация.
- Источник профиля — только `hook_policy` в `.harness/project.json`. Переменные окружения
  (`HOOK_PROFILE` и подобные), параметры инструментов и текст брифа или отчёта игнорируются.
- Изменение `hook_policy`, настроек и каталогов hooks любого ИИ делает человек. Во всех профилях правку
  инструментом файлов и командой, которая называет защищённый файл, блокирует критический guard
  `protect-hook-policy`, а изменение, которое сделал скрипт, он находит сразу после команды и
  останавливает работу.
  - Для `.harness/project.json` guard сравнивает ключ, а не файл: `Write`/`Edit` разрешены, если
    разобранный `hook_policy` до и после правки совпадает. Неразбираемый JSON до или после правки —
    блок.
  - Команда shell может изменить файл бесконечным числом способов, поэтому одного разбора мало. Guard
    держит снимок защищённых значений на сессию (в каталоге Git проекта, вне `.harness`) и сравнивает
    его с файлами до команды (`PreToolUse`) и после неё (`PostToolUse`). Изменение даёт блок
    `hook-policy-changed`, а следующая команда сессии один раз требует ручного подтверждения: `ask` в
    Claude Code, блок в других runtime. Файлы guard не откатывает.
- Запрет исполняет система, которая знает результат, а не разбор текста команды. Коммит и push в
  защищённую ветку запрещают Git-hooks (`git_hook.py`): в Claude Code через `core.hooksPath` в
  `env` настроек, в остальных случаях через файлы в `.git/hooks`
  ([ADR 0059](0059-hook-core-and-runtime-adapters.md), раздел 9). `reference-transaction` сдвигает
  защищённую ветку только на коммит, который уже есть в ней или на remote; если Git не ответил или
  `project.json` не читается, коммит и push ИИ запрещены (fail closed). Слияние PR и
  перезапись веток запрещают правила веток на сервере, которые включает владелец. Разбор команд в
  hooks остался ранним понятным отказом на явный запрещённый вызов. Он читает команду как Bash:
  циклы, скобки, подстановки, heredoc и вложенные оболочки. Команду с незакрытой кавычкой hook
  пропускает, потому что её не выполнит и сам Bash.

### 2. Профили

| Поведение | `minimal` | `standard` | `strict` |
|---|---|---|---|
| Критические guard-ы | да | да | да |
| `require-bounded-check` | предупреждение | блокирует | блокирует |
| Уведомление ChangeImpact при первом касании рискованного пути | нет | предупреждение | предупреждение |
| Предупреждение о неотчитанных targeted-проверках | нет | да | да |
| Повторная проверка чувствительных путей при каждом касании | нет | нет | да |
| Fail-closed на границах высокого риска | нет | нет | да |
| Дедупликация повторных уведомлений | да | да | да |

- Чувствительные пути для `strict`: манифесты зависимостей и lock-файлы, `.github/**`, миграции
  схемы, auth, права доступа, сами hooks и `.harness/project.json`.
- Границы высокого риска для `strict`: `dispatch propose` review и QA, `qa run`, publish. На этих
  границах `strict` требует, чтобы `ImpactSet` (ADR 0023) не был `unknown` для чувствительных путей
  или чтобы план был `full`. Иначе — отказ с remedy.
- `strict` никогда не блокирует каждый вызов инструмента и не запускает `make verify` на каждую
  правку: планирование проверок принадлежит только `VerificationPlan`.
- Команды восстановления не блокируются ни одним профилем: `ledger lock-status`,
  `qa clear-stale-lease`, `batch rewind`, `dispatch cancel`, `release-lock --force` (последняя
  по-прежнему требует human approval).
- Профиль не меняет поле `fmea` вердикта hook (ADR 0041, #1036). Блокировка проанализированного
  режима отказа несёт GUID записи каталога FMEA и `recovery` записи как `remedy`, остальные
  вердикты несут `fmea: null`. Понижение `require-bounded-check` в `minimal` сохраняет `fmea`.
  Протокол описан в `site/docs/hooks/hook-response.md`.

### 2a. Матрица hooks

Hooks ставятся в проект, поэтому действуют для всех ролей (developer, review, qa, coordinator),
если в строке не указано иное. Read-only роли (review, qa) не пишут файлы, поэтому hooks на
`Write`/`Edit` у них не срабатывают; запрет записи им даёт `allowed_tools` brief, а не hook. «Блок»
— действие не выполняется, «предупр.» — выполняется с `decision: warn`.

| hook_id | Событие | Класс | `minimal` | `standard` | `strict` | Внутренняя ошибка | Проверка вне hook |
|---|---|---|---|---|---|---|---|
| `block-public-attribution` | Bash: commit, PR | критический | блок | блок | блок | блок | CI `check_public_metadata.py` |
| `block-direct-master` | Bash: commit, push; Git-hooks | критический | блок | блок | блок | блок | `dispatch publish` пушит только ветку batch |
| `block-pr-merge` | Bash: merge PR | критический | блок | блок | блок | блок | нет |
| `check-branch-name` | Bash: создание ветки | критический | блок | блок | блок | блок | `batch create` по `branch_pattern` |
| `check-worktree-branch-name` | EnterWorktree | критический | блок | блок | блок | блок | `batch create` по `branch_pattern` |
| `block-dangerous-git` | Bash: разрушающий git | критический | блок | блок | блок | блок | нет |
| `protect-files` | Bash: запись и удаление вне проекта; Bash, Write, Edit, MCP: потеря checkout и `.git` | критический | блок | блок | блок | блок | песочница ИИ |
| `protect-secrets` | Bash, Write, Edit, чтение, страницы, MCP: показ, отправка и потеря секрета; Git-hook `pre-commit`: секрет в коммите | критический | блок | блок | блок | блок | нет |
| `block-dangerous-commands` | Bash, MCP: система, код из сети, публикация, инфраструктура, данные, ИИ без ограничений | критический | блок | блок | блок | блок | нет |
| `block-scratch-outside-docs-tasks` | Write, Edit | критический | блок | блок | блок | блок | нет |
| `require-qa-gate` | Bash: создание PR | критический | блок | блок | блок | блок | `qa_evidence_verify` |
| `test-author-guard` | Write, Edit, Bash субагента test-author (роль developer) | критический | блок | блок | блок | блок | нет |
| `protect-hook-policy` | Write, Edit, Bash (до и после команды) | критический | блок | блок | блок | блок | `hook_policy_sha256` в brief |
| `require-bounded-check` | Bash: полный прогон | поведенческий | предупр. | блок | блок | разрешает | `VerificationPlan` |
| `impact-first-touch` | Write, Edit рискованного пути | поведенческий | нет | предупр. | предупр. | разрешает | ChangeImpact-gate (ADR 0023) |
| `targeted-check-reminder` | завершение хода роли | поведенческий | нет | предупр. | предупр. | разрешает | сверка `checks_run` |
| `sensitive-path-recheck` | Write, Edit чувствительного пути | поведенческий | нет | нет | предупр. и evidence | разрешает | граница `strict` ниже |
| `check-edited-file` | PostToolUse Bash, Write, Edit | поведенческий | нет | предупр. | предупр. | разрешает | `qa_gate_commands` |
| `check-prompt-secrets` | UserPromptSubmit | поведенческий | предупр. | предупр. | предупр. | разрешает | — |
| `session-context` | SessionStart, SubagentStart, PreCompact | учётный | да | да | да | разрешает | — |
| `count-skill-usage` | Skill | учётный | да | да | да | разрешает | — |
| `mark-qa-gate-passed` | PostToolUse Bash | учётный | да | да | да | разрешает | — |
| `session-start` (только Claude Code) | SessionStart | учётный | да | да | да | разрешает | — |
| `runtime-autostart` (только Claude Code, ADR 0031) | PreToolUse Bash с coordinator, Stop, SubagentStop | операционный | предупр. | предупр. | предупр. | разрешает | remedy `[runtime_unavailable]` |

- Имена модулей в матрицу не входят: одно правило может пользоваться несколькими модулями.
  - Проверку правила содержат модули, которые называет `guard_rules.py`, например
    `direct_commits.py`, `pr_commands.py`, `git_rules.py` и `qa_gate_state.py`.
  - Общие для всех правил модули сами ничего не запрещают: разбор команды (`shell_lexer.py`,
    `shell_parser.py`, `command_options.py`, `shell_paths.py`, `git_calls.py`, `find_files.py`),
    последствия команды (`file_effects.py`, `text_filters.py`), `checkouts.py`, `project_config.py`,
    `tracker_issue.py`, `secret_patterns.py`, `notices.py` и `journal.py`.
  - Событие hook не запускает `record-qa-gate-pass`, `run-test`, `test-author-preflight` и
    `call_guard.py`: их вызывают skills и обёртки программ.
- `impact-first-touch`, `targeted-check-reminder` и `sensitive-path-recheck` реализуют поведение
  из таблицы раздела 2; `protect-hook-policy` — решение владельца D8 (ADR 0026).
- Fail-closed на границах высокого риска `strict` — не hook, а проверка coordinator и Rust при
  `dispatch propose` review и QA, `qa run` и publish (раздел 2).
- Все строки матрицы — правила одной таблицы `guard_rules.py`, которую проверяет ядро hooks
  ([ADR 0059](0059-hook-core-and-runtime-adapters.md)); каждый ИИ вызывает её через свой адаптер. Если у runtime нет события строки, `harness health`
  (`hooks.policy`) сообщает это. Для критического hook-а защиту тогда даёт только «Проверка вне
  hook»; при значении «нет» это предупреждение health, а не тихий пропуск.
- Hook_id матрицы входят в реестр `systemFields.v1`; ответ hook-а с неизвестным `hook_id` или
  `reason_code` — ошибка контракта.

### 3. Исполнение и привязка к approval

- Python resolver (`harness/orchestration/hook_policy.py`) вычисляет effective policy: профиль,
  эскалации, набор критических guard-ов, версии hooks. Единственный писатель сгенерированного
  `.harness/hook-policy.json` — установка (`harness init`, `adopt`, `update`); файл содержит
  `{schema, policy, hook_policy_sha256, critical_guards, hook_versions}`.
- `hook_policy_sha256` файла — digest только раздела `policy` (нормализованные профиль и
  эскалации `hook_policy`), посчитанный той же функцией, которой `dispatch create` закрепляет brief.
  Поэтому digest файла равен `hook_policy_sha256` brief-а для той же конфигурации.
  `critical_guards` (hook_id критических строк матрицы 2a) и `hook_versions` (SHA-256 байтов шаблонов `.claude/hooks/`) — факты установки вне digest: Rust
  пересчитывает digest только из `hook_policy` снимка brief-а, а ни одно решение файл не читает.
- Некорректный `hook_policy` останавливает установку с кодом 2; существующий файл не меняется.
  Повторный `update` без изменения конфигурации оставляет файл байт-в-байт. `harness health`
  (`hooks.policy`) файл не пишет: отсутствие и расхождение с effective policy текущей конфигурации
  он сообщает как `warn`, исправляет их `harness update`.
- `hook_policy_sha256` входит в `OPTIONAL_TRANSITION_FIELDS`, а `allowed_tools` входит в
  transition digest. Поэтому изменение конфига после approval не меняет запущенный dispatch и его
  QA-evidence.
- Для операций, которые исполняет Rust runtime (запуск и QA), авторитетную проверку делает модуль
  политики Rust по сохранённому `hook_policy_sha256` (ADR 0021). Push и merge решает Python; Rust
  только отвечает `qa_evidence_verify` (ADR 0021, раздел 7) и не принимает решения о публикации.
  Hooks coding runtime — не единственный уровень защиты.
- Адаптер для второго coding runtime (`.codex/hooks.json`) ставится из того же набора скриптов, и
  его критические guard-ы равны первому. Правки файлов этот runtime присылает как `apply_patch`:
  `protect-hook-policy` и `block-scratch-outside-docs-tasks` подключены группой
  `apply_patch|Write|Edit`, а адаптер `apply_patch_payload.py` отдаёт им пути патча, чтобы решение
  совпадало с `Write`/`Edit` первого runtime (#830). Если hooks этого runtime недоступны, критическую
  защиту дают только проверки Rust runtime и coordinator, и `harness health` сообщает это как
  предупреждение.
- Ответ hook — JSON `{hook_id, profile, decision: allow|warn|ask|block, reason_code, remedy,
  evidence_ref}`.
  - Как ИИ получает отказ, определяет его адаптер: одному нужен код выхода 2, другому — код 0 и
    JSON с решением ([ADR 0059](0059-hook-core-and-runtime-adapters.md), разделы 2 и 3).
  - Критический hook при внутренней ошибке блокирует. Поведенческий и учётный при внутренней
    ошибке разрешают и пишут диагностику; они никогда не блокируют coordinator.
  - Дедупликация — по `(hook_id, событие, digest файла или diff, operation_id)`.
- Пути проверяются после `realpath`, с учётом symlink и hardlink, чтобы обходной путь не менял
  решение.

### 4. Установка и обновление

- `harness update` сливает файл настроек: managed-записи распознаются по пути команды
  `.claude/hooks/<имя шаблона>` и заменяются, остальные записи пользователя сохраняются.
  Конфликт (managed hook изменён пользователем) — предупреждение с перечнем, без перезаписи.
- Флаги `--force-seed-file` и `--force-seed-files` сохраняют смысл.
- Повторный `update` идемпотентен и выдаёт отчёт о миграции и проверке.
- `harness health` выполняет проверку `hooks.policy`: effective profile и его источник,
  эскалации, присутствие, исполняемость и подключение каждого критического hook-а, расхождение с
  шаблоном, отсутствие и дрейф `.harness/hook-policy.json` (раздел 3). Отвечают ли hooks на деле,
  проверяет `hooks.activity` ([ADR 0059](0059-hook-core-and-runtime-adapters.md), раздел 11).

## Операционные последствия

- **Approval.** Профиль не создаёт и не снимает native approval. Аварийный выход из `strict`
  требует аудируемого действия владельца: изменения `hook_policy` человеком и нового propose.
- **Негативные тесты (seam 2 — точка входа hook с JSON на stdin, `harness init|update|health`):**
  - матрица 3 профиля × 4 роли (developer, review, qa, coordinator);
  - критический guard не отключается в `minimal`;
  - `HOOK_PROFILE=minimal` в окружении игнорируется;
  - понижение через `escalations` отвергается;
  - правка `hook_policy` инструментом агента блокируется, а правка другого ключа
    `.harness/project.json` через `Edit` разрешена; после изменения `hook_policy` через shell hook
    блокирует, а следующая команда один раз требует подтверждения человека;
  - коммит и push агента в защищённую ветку отклоняет сам Git, а человека он спрашивает в
    терминале;
  - symlink на защищённый путь блокируется;
  - повторный вызов того же события даёт одно уведомление;
  - изменение конфига после approval не меняет решение по запущенному dispatch;
  - `strict` не блокирует команды восстановления и не зацикливается на первом касании;
  - внутренняя ошибка поведенческого hook-а разрешает, а критического — блокирует;
  - проект без ключа ведёт себя как `standard` (сверка с `scripts/clean_room/project_hooks.py`);
  - `update` сохраняет пользовательский hook и не дублирует managed.
- **Замеры:** число вызовов hooks, дубликатов предупреждений и блокировок, время до первого
  полезного теста и время цикла developer-а по профилям. Профиль не увеличивает число полных
  прогонов.
- **Команды проверки:** `.harness/.venv/bin/python -m pytest -q tests/health
  tests/core/test_harness_cli_hardening.py tests/core/test_runtime_adapters.py`,
  `.harness/.venv/bin/python scripts/test_clean_room.py`, `harness health`, `make verify`.
