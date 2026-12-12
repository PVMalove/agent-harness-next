# Декларативный слой драйверов hooks для нескольких runtime

**Статус: PROPOSED (2026-12-12).** Вводит единый слой `RuntimeHookDriver` для `claude`, `codex`
и `gemini` в упаковщике, `harness health` и runtime-конверте hooks.

## Контекст системы

Проектные hooks в `.claude/hooks/` работают поверх конверта `hook_response.py`, а их подключение и
проверку описывают `harness/health/runtime_contract.py` и `harness/health/hook_settings.py`.
Для Claude Code и Codex события назывались одинаково (`PreToolUse`, `Stop`, `SubagentStop`),
а различия ограничивались инструментом `apply_patch` в Codex и отдельными проверками
`CLAUDE_PROJECT_DIR` / `turn_id` внутри `hook_response.py` и отдельных скриптов.

Google Gemini CLI (`.gemini/settings.json`) использует другие имена событий (`BeforeTool`,
`AfterTool`, `AfterAgent`, `SessionStart`, `SessionEnd`), другие имена инструментов
(`run_shell_command`, `write_file`, `replace`, `activate_skill`), переменную `GEMINI_PROJECT_DIR`
и строгий JSON на stdout при коде возврата `0`. Дальнейшее добавление частных веток в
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
- **Единый каталог hooks и наблюдений.** Все 16 существующих скриптов `.claude/hooks/*.sh`
  остаются единственной реализацией правил безопасности; `hook-observations` фиксируют фактический
  `runtime` (`claude`, `codex`, `gemini`) и нативные события/инструменты.
- **Совместное владение `.gemini/settings.json`.** Как и `.codex/hooks.json` у Codex, файл
  `.gemini/settings.json` разделяется между проектными guards (`hook_settings.py`) и
  lifecycle-событиями (`runtime_events.py`) с раздельным учётом владения записями и сохранением
  пользовательских секций.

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
- До перевода ADR в `ACCEPTED` требуется live-spike на `@google/gemini-cli` для подтверждения
  точных полей `tool_input` (`file_path` vs `path` у `write_file`/`replace`), наличия кода выхода
  команды в `AfterTool` (решение о подключении `mark-qa-gate-passed.sh`), поведения при пустом
  vs `{}` stdout на коде `0` и поддержки вердикта `ask` в `BeforeTool`.
