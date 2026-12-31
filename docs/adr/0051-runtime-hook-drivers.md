# Декларативный слой драйверов hooks для нескольких runtime

**Статус: SUPERSEDED (2026-12-30) — исполнение и описание hooks заменены
[ADR 0059](0059-hook-core-and-runtime-adapters.md); сведения о протоколе Gemini CLI остаются в силе.** Задача #1445; реализация — тикеты #1447 и #1452 эпика #1444.
Дополняет [ADR 0050](0050-gemini-acp-adapter.md). Вводит единый слой `RuntimeHookDriver` для
`claude`, `codex` и `gemini` в упаковщике, `harness health` и runtime-конверте hooks.

## Контекст системы

Проектные hooks в `.claude/hooks/` работают поверх конверта `hook_response.py`, а их подключение и
проверку описывают `harness/health/runtime_contract.py` и `harness/health/hook_settings.py`. Для
Claude Code и Codex события назывались одинаково (`PreToolUse`, `Stop`, `SubagentStop`), а
различия ограничивались инструментом `apply_patch` в Codex и отдельными проверками
`CLAUDE_PROJECT_DIR` / `turn_id` внутри `hook_response.py` и скриптов.

Google Gemini CLI (`@google/gemini-cli` `0.73.0`, `.gemini/settings.json`) использует другие имена
событий (`BeforeTool`, `AfterTool`, `AfterAgent`, `SessionStart`, `SessionEnd`), другие имена
инструментов (`run_shell_command`, `write_file`, `replace`, `activate_skill`), переменную
`GEMINI_PROJECT_DIR` (экспортируя при этом и `CLAUDE_PROJECT_DIR` для совместимости) и собственные
правила разбора `stdout` при коде возврата `0`. Добавление новых частных веток в
`hook_response.py` и `hook_settings.py` размывает контракт между упаковщиком, проверками
`hooks.policy` и исполнением hooks.

## Действующий контракт

Ниже описан целевой контракт, который реализуют тикеты `#1447` и `#1452` (в ветке `#1445`
`RuntimeHookDriver`, `hook_drivers.py` и `GEMINI_SUPPORT` ещё не добавлены в код):

- **Единое описание драйвера (`RuntimeHookDriver`).** В `harness/health/runtime_contract.py` для
  каждого поддерживаемого runtime (`claude`, `codex`, `gemini`) декларативно задаются:
  - файл конфигурации guards и его шаблон (`settings.local.json.tmpl`, `codex-hooks.json.tmpl`,
    `gemini-settings.json.tmpl`);
  - таблица соответствия канонических и нативных пар `(событие, инструмент)` и матрица
    подтверждённой поддержки `support`;
  - правило рендера и разбора команд hooks для `hook_settings.py` и `runtime_events.py`.
- **Stdlib-слой исполнения (`hook_drivers.py`).** Рядом с `harness/project/hooks/hook_response.py`
  поставляется stdlib-модуль `hook_drivers.py`, загружаемый без создания `__pycache__` внутри
  `.claude/hooks/` (требование `harness uninstall`). Драйвер определяет активный runtime по сигналам
  payload и окружения, нормализует входной stdin-payload до вызова внутреннего `.sh`-скрипта и
  рендерит выход по правилам активного runtime. Поскольку `0.73.0` выставляет в окружении hooks
  одновременно `GEMINI_PROJECT_DIR`/`GEMINI_SESSION_ID` и `CLAUDE_PROJECT_DIR`, сигналы Gemini
  проверяются строго до `CLAUDE_PROJECT_DIR`.
- **Матрица `GEMINI_SUPPORT` и ключи `tool_input` (`@google/gemini-cli` `0.73.0`).** Общие поля
  stdin-payload: `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `timestamp` (для
  `AfterAgent` также `prompt`, `prompt_response`, `stop_hook_active`). Подтверждённые пары:
  - `("PreToolUse", "Bash")` ↔ `("BeforeTool", "run_shell_command")`: `tool_input.command`;
  - `("PreToolUse", "Write")` ↔ `("BeforeTool", "write_file")`: `tool_input.file_path`;
  - `("PreToolUse", "Edit")` ↔ `("BeforeTool", "replace")`: `tool_input.file_path` (дополнительно
    передаются `old_string`, `new_string`, `instruction`);
  - `("PreToolUse", "Skill")` ↔ `("BeforeTool", "activate_skill")`: `tool_input.name` →
    каноническое `tool_input.skill`;
  - `("Stop", "*")` ↔ `("AfterAgent", "*")`.

  **Исключения из `GEMINI_SUPPORT`:**
  - `("PostToolUse", "Bash")` (`mark-qa-gate-passed.sh`) не подключается: в `0.73.0` событие
    `AfterTool` вызывается и после команды с ненулевым кодом выхода (подтверждено на `exit 7`), а
    `tool_response` содержит только `{llmContent, returnDisplay}` без структурированного числового
    поля кода выхода (`Exit Code: 7` попадает лишь как текст в `<untrusted_context>` внутри
    `llmContent`). Принято то же решение, что для `CODEX_SUPPORT` в
    `harness/health/hook_settings.py`, чтобы упавший QA не записывал маркер прохождения.
  - `("PreToolUse", "EnterWorktree")`, `("PreToolUse", "MultiEdit")`,
    `("PreToolUse", "NotebookEdit")` и `("SubagentStop", "*")` отсутствуют в Gemini CLI и в матрицу
    не входят.
- **Формат ответа для Gemini.**
  - Разрешение (`allow`): драйвер печатает `{}\n` в stdout и завершается с кодом `0` (CLI принимает
    как `{}`, так и пустой stdout, тогда как не-JSON текст при коде `0` выводит в stderr как
    `Hook system message: ...`).
  - Блокировка (`deny`): детерминированный отказ `BeforeTool` возвращается с кодом `0` и JSON
    `{"decision": "deny", "reason": "..."}`; fail-closed ошибки (неразбираемый payload, сбой
    скрипта) возвращают код `2` с причиной в stderr. Оба варианта останавливают выполнение
    инструмента и не вызывают `AfterTool`.
  - Подтверждение (`ask`): JSON `{"decision": "ask", "reason": "..."}` распознаётся CLI только для
    интерактивного подтверждения; в неинтерактивном режиме `gemini -p` такой ответ блокирует
    завершение в ожидании ввода, поэтому в headless-сессиях драйвер переводит `ask` в отказ.
- **Единый каталог hooks и совместное владение `.gemini/settings.json`.** Все 16 скриптов
  `.claude/hooks/*.sh` остаются единственной реализацией правил безопасности; `hook-observations`
  фиксируют фактический `runtime` и нативные события/инструменты. Файл `.gemini/settings.json`
  разделяется между проектными guards (`hook_settings.py`) и lifecycle-событиями
  (`runtime_events.py`) с раздельным учётом владения и сохранением пользовательских секций; поле
  `hooksConfig.enabled` по умолчанию равно `true`.

## Рассмотренные варианты

- **Точечная нормализация прямо внутри `hook_response.py` и маппинг в `hook_settings.py`** —
  отклонён: сохраняет разбросанные проверки runtime (`apply_patch` Codex, `CLAUDE_PROJECT_DIR`
  Claude) и усложняет добавление четвёртого runtime.
- **Отдельный процесс-мост `.claude/hooks/gemini-hook-bridge.py`, вызываемый только из
  `.gemini/settings.json`** — отклонён: запускает два вложенных Python-процесса на каждый вызов
  инструмента и усложняет разбор подключённых скриптов в `hook_settings.py` и `hook-observations`.

## Операционные последствия

- Рефакторинг затрагивает действующие контуры Claude и Codex: реализация в `#1447` обязана
  сохранить обратную совместимость всех существующих hooks, пройти parity-тесты `system_fields` /
  `hooks.policy` и clean-room проверки `project_hooks` и `branch_hooks`.
- **Доверие рабочему каталогу (подтверждено матрицей live-spike на `0.73.0`).** Без записи
  каталога в `~/.gemini/trustedFolders.json` и без `--skip-trust` headless-запуск `gemini -p`
  завершается с кодом `55`. Флаг `--skip-trust` (и `GEMINI_CLI_TRUST_WORKSPACE=true`) разрешает
  запуск (`rc=0`), но не включает проектные hooks из `.gemini/settings.json` (даже при явном
  `hooksConfig.enabled: true`). Проектные hooks срабатывают только при наличии каталога проекта в
  `~/.gemini/trustedFolders.json` со статусом `TRUST_FOLDER`. Это требование отражается в поле
  `verify` адаптера Gemini в `harness/health/hook_settings.py` и в документации discovery.
- **Граница с ACP.** Поведение hooks в режиме `gemini --acp` (отсутствие вызовов `BeforeTool` и
  `AfterTool`) и альтернативный механизм контроля прав описаны в
  [ADR 0050](0050-gemini-acp-adapter.md): проектные hooks `.gemini/settings.json` защищают
  интерактивные и headless `gemini -p` сессии.
