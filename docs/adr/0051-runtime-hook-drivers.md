# Декларативный слой драйверов hooks для нескольких runtime

**Статус: ACCEPTED (2026-12-12).** Задача #1445 (перенумерован с `0050` после перенумерации
[ADR 0050](0050-gemini-acp-adapter.md)). Вводит единый слой `RuntimeHookDriver` для `claude`,
`codex` и `gemini` в упаковщике, `harness health` и runtime-конверте hooks.

## Контекст системы

Проектные hooks в `.claude/hooks/` работают поверх конверта `hook_response.py`, а их подключение и
проверку описывают `harness/health/runtime_contract.py` и `harness/health/hook_settings.py`.
Для Claude Code и Codex события назывались одинаково (`PreToolUse`, `Stop`, `SubagentStop`),
а различия ограничивались инструментом `apply_patch` в Codex и отдельными проверками
`CLAUDE_PROJECT_DIR` / `turn_id` внутри `hook_response.py` и отдельных скриптов.

Google Gemini CLI (`@google/gemini-cli` `0.73.0`, `.gemini/settings.json`) использует другие имена
событий (`BeforeTool`, `AfterTool`, `AfterAgent`, `SessionStart`, `SessionEnd`), другие имена
инструментов (`run_shell_command`, `write_file`, `replace`, `activate_skill`), переменную
`GEMINI_PROJECT_DIR` (при этом дополнительно экспортирует `CLAUDE_PROJECT_DIR` для совместимости) и
собственные правила обработки `stdout` при коде возврата `0`. Дальнейшее добавление частных веток в
`hook_response.py` и `hook_settings.py` размывает контракт между упаковщиком, проверками
`hooks.policy` и исполнением hooks.

## Действующий контракт

- **Единое описание драйвера (`RuntimeHookDriver`).** В `harness/health/runtime_contract.py` для
  каждого поддерживаемого runtime (`claude`, `codex`, `gemini`) декларативно задаются:
  - файл конфигурации guards и его шаблон (`settings.local.json.tmpl`, `codex-hooks.json.tmpl`,
    `gemini-settings.json.tmpl`);
  - таблица соответствия канонических и нативных пар `(событие, инструмент)` и матрица
    подтверждённой поддержки `support`;
  - правило рендера и разбора команд обработчиков для `hook_settings.py` и `runtime_events.py`.
- **Stdlib-слой исполнения (`hook_drivers.py`).** Рядом с `harness/project/hooks/hook_response.py`
  поставляется stdlib-модуль `hook_drivers.py`, который грузится без создания `__pycache__` внутри
  `.claude/hooks/` (сохраняя требование `harness uninstall`). Он определяет активный runtime по
  документированным сигналам payload/env, нормализует входной stdin-payload в канонический вид
  до вызова внутреннего `.sh`-скрипта (включая `apply_patch` Codex и инструменты/переменные Gemini)
  и рендерит выход (`stdout` JSON / код возврата / `ask`) по правилам конкретного runtime.
  **Порядок определения runtime:** сигналы Gemini (`GEMINI_PROJECT_DIR`, `GEMINI_SESSION_ID` или
  `hook_event_name` из `{"BeforeTool", "AfterTool", "AfterAgent"}`) проверяются строго **до**
  `CLAUDE_PROJECT_DIR`, потому что Gemini CLI `0.73.0` выставляет обе переменные одновременно.
- **Нормализация payload и матрица `support` для Gemini (`@google/gemini-cli` `0.73.0`).**
  Общие поля stdin-payload: `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `timestamp`
  (для `AfterAgent` дополнительно `prompt`, `prompt_response`, `stop_hook_active`). Подтверждённые
  соответствия и матрица `GEMINI_SUPPORT`:
  - `("PreToolUse", "Bash")` ↔ `("BeforeTool", "run_shell_command")`: `tool_input.command` →
    `tool_input.command`;
  - `("PreToolUse", "Write")` ↔ `("BeforeTool", "write_file")`: `tool_input.file_path` →
    `tool_input.file_path`;
  - `("PreToolUse", "Edit")` ↔ `("BeforeTool", "replace")`: `tool_input.file_path` →
    `tool_input.file_path` (вход также несёт `old_string`, `new_string`, `instruction`);
  - `("PreToolUse", "Skill")` ↔ `("BeforeTool", "activate_skill")`: `tool_input.name` →
    `tool_input.skill` (для `count-skill-usage.sh`);
  - `("Stop", "*")` ↔ `("AfterAgent", "*")`.

  **Исключения из `GEMINI_SUPPORT`:**
  - `("PostToolUse", "Bash")` (`mark-qa-gate-passed.sh`) **не подключается**: в `0.73.0` событие
    `AfterTool` вызывается и при ненулевом коде возврата команды (подтверждено на `exit 7`), а
    `tool_response` содержит только `{llmContent, returnDisplay}` без структурированного числового
    поля кода выхода (`Exit Code: 7` появляется лишь как недоверенный текст внутри
    `<untrusted_context>` в `llmContent`). Подключение `mark-qa-gate-passed.sh` несло бы риск
    записи `.claude/.qa-gate/passed` после упавшего QA-прогона — принято то же решение, что и для
    `CODEX_SUPPORT` в `harness/health/hook_settings.py`.
  - `("PreToolUse", "EnterWorktree")`, `("PreToolUse", "MultiEdit")`,
    `("PreToolUse", "NotebookEdit")` и `("SubagentStop", "*")` отсутствуют в модели инструментов и
    событий Gemini CLI и в `GEMINI_SUPPORT` не входят.
- **Рендер ответа для Gemini (`stdout` JSON, `exit 2`, `ask`).**
  - При разрешении (`allow`) драйвер всегда печатает `{}\n` на stdout и завершается с кодом `0`
    (CLI принимает и пустой stdout, и `{}`, но произвольный не-JSON текст при коде `0` выводится в
    stderr как `Hook system message: ...`).
  - При блокировке (`deny`) оба варианта — код возврата `2` с причиной в stderr и код `0` с JSON
    `{"decision": "deny", "reason": "..."}` — останавливают вызов инструмента
    (`Tool execution blocked: ...`) и предотвращают `AfterTool`. В критичных hooks fail-closed
    ошибки (неразбираемый payload, сбой скрипта) возвращают код `2`, а штатный отказ драйвера может
    отдавать `{"decision": "deny", "reason": "..."}` без лишнего предупреждения о сбое hook.
  - Вердикт `{"decision": "ask", "reason": "..."}` распознаётся парсером `DefaultHookOutput`, но в
    неинтерактивном режиме `gemini -p` вызывает зависание в ожидании подтверждения (в live-spike
    прервано по таймауту 8 с). В headless/неинтерактивном режиме драйвер переводит `ask` в `deny`
    (код `2`).
- **Единый каталог hooks и наблюдений.** Все 16 существующих скриптов `.claude/hooks/*.sh`
  остаются единственной реализацией правил безопасности; `hook-observations` фиксируют фактический
  `runtime` (`claude`, `codex`, `gemini`) и нативные события/инструменты.
- **Совместное владение `.gemini/settings.json`.** Как и `.codex/hooks.json` у Codex, файл
  `.gemini/settings.json` разделяется между проектными guards (`hook_settings.py`) и
  lifecycle-событиями (`runtime_events.py`) с раздельным учётом владения записями и сохранением
  пользовательских секций. Поле `hooksConfig.enabled` по умолчанию равно `true`.

## Рассмотренные варианты

- **Точечная нормализация прямо внутри `hook_response.py` и маппинг в `hook_settings.py`** —
  отклонён: быстрее в реализации, но сохраняет расхождение между логикой `apply_patch` Codex,
  частными проверками `CLAUDE_PROJECT_DIR` и новой логикой Gemini, усложняя добавление четвёртого
  runtime.
- **Отдельный процесс-мост `.claude/hooks/gemini-hook-bridge.py`, вызываемый только из
  `.gemini/settings.json`** — отклонён: запускает два вложенных Python-процесса на каждый вызов
  инструмента в Gemini и усложняет разбор подключённых скриптов в `hook_settings.py` и
  `hook-observations`.

## Операционные последствия

- Рефакторинг затрагивает действующие контуры Claude и Codex: реализация обязана сохранить
  обратную совместимость всех существующих hooks, пройти parity-тесты `system_fields` /
  `hooks.policy` и clean-room проверки `project_hooks` и `branch_hooks`.
- **Доверие рабочему каталогу.** В `@google/gemini-cli` `0.73.0` проектные hooks из
  `.gemini/settings.json` выполняются только после добавления каталога проекта в
  `~/.gemini/trustedFolders.json` (`TRUST_FOLDER`); одного флага `--skip-trust` без записи в
  `trustedFolders.json` недостаточно (клиент пропускает проектные hooks). Эту предпосылку нужно
  отражать в тексте `verify` адаптера в `hook_settings.py` и в документации.
- **Граница с ACP.** В режиме `gemini --acp` `0.73.0` события `BeforeTool` и `AfterTool` не
  вызываются (вызываются только `AfterAgent` и `SessionEnd`), поэтому проектные hooks в
  `.gemini/settings.json` защищают интерактивные и headless (`gemini -p`) сессии, а для внешних
  ACP-воркеров действуют `--policy` и `session/request_permission` по
  [ADR 0050](0050-gemini-acp-adapter.md).
