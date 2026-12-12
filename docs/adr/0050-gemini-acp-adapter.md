# Единый ACP-транспорт для адаптеров Gemini CLI и изоляция test-author

**Статус: ACCEPTED (2026-12-12).** Задача #1445 (перенумерован с `0049` из-за принятого
[ADR 0049](0049-runtime-store-paged-read.md) на `origin/master`). Фиксирует транспортный контракт
внешних адаптеров Google Gemini CLI (`harness/adapters/gemini_worker.py` и
`harness/orchestration/adapters/gemini.py`), аттестацию в контейнерном исполнителе (ADR 0025),
границу изоляции `test-author` и подтверждённые live-spike факты `@google/gemini-cli` `0.73.0` для
зависимых срезов эпика `#1444`.

## Контекст системы

Харнесс поддерживает два вида внешних адаптеров на примере Claude: standalone stdlib-адаптер
`.harness/adapters/<runtime>_worker.py` для supervised-, detached- и Docker-запусков (ADR 0022,
ADR 0025) и наблюдаемый адаптер `harness/orchestration/adapters/<runtime>.py` с интерактивным
подтверждением инструментов через консоль (`runtime_permissions.py`).

В Google Gemini CLI (`@google/gemini-cli` `0.73.0`) флаг `--allowed-tools` объявлен deprecated в
пользу TOML Policy Engine (`--policy`), headless-вызов `gemini -p --output-format stream-json`
работает как одноразовый промпт без двунаправленного `input-format stream-json`, а интерактивный
протокол с обратным вызовом `session/request_permission` реализован поверх NDJSON JSON-RPC 2.0 по
`stdio` в режиме `gemini --acp`. Кроме того, для субагентов `.gemini/agents/*.md` не подтверждена
поддержка scoped hooks, способных жёстко ограничить зону записи `test_paths` для `test-author`.

## Действующий контракт

- **Единый ACP-транспорт (`@google/gemini-cli` `0.73.0`).** Оба адаптера —
  `harness/adapters/gemini_worker.py` и `harness/orchestration/adapters/gemini.py` — запускают
  `gemini --acp` (флаг `--experimental-acp` устарел) по NDJSON JSON-RPC 2.0 через `stdin`/`stdout`
  без TTY, передавая `-m <model>`, `--policy <generated.toml>` и при необходимости
  `--include-directories <dir>` и `--skip-trust`:
  - `initialize` (`protocolVersion: 1`, `clientCapabilities: {}`) возвращает `protocolVersion`,
    `authMethods`, `agentInfo` (`name: "gemini-cli"`, `version: "0.73.0"`) и `agentCapabilities`.
  - `session/new` (`{"cwd": "<worktree>", "mcpServers": []}`) возвращает `sessionId`,
    `modes` (`availableModes`, `currentModeId`) и `models` (`availableModels`, `currentModelId`).
    Поле `cwd` в ответе не дублируется (оно связывается в `loadCliConfig`), поэтому адаптер
    проверяет `models.currentModelId` против `brief["resolved_model"]`; смена модели доступна через
    `session/set_model` (`{"sessionId", "modelId"}`).
  - Нативная проверка записи (`worker_write_probe.py`) выполняется в той же ACP-сессии до основного
    промпта задачи.
  - `session/prompt` (`{"sessionId", "prompt": [{"type": "text", "text": "..."}]}`) возвращает
    `stopReason`, `usage` (`inputTokens`, `outputTokens`, `cachedReadTokens`, `thoughtTokens`,
    `totalTokens`) и `_meta.quota`.
  - Уведомления `session/update` несут типы `agent_message_chunk`, `agent_thought_chunk`,
    `tool_call`, `tool_call_update`, `available_commands_update`, `usage_update`. В allowlisted
    `harness-event` транслируются только безопасные события; `agent_thought_chunk` и сырые входы
    инструментов отбрасываются.
- **Контроль прав без bypass.** Флаг `--yolo` и режим `--approval-mode yolo` запрещены.
  Оба рубежа обязательны совместно, потому что в `gemini --acp` `0.73.0` проектные hooks
  `BeforeTool`/`AfterTool` не вызываются (`Session.runTool` вызывает `invocation.execute` напрямую,
  минуя `CoreToolScheduler`), а встроенная политика `sandbox-default.toml` автоматически пропускает
  часть read-only shell-команд (`echo`, `cat`, `ls`, `grep` и др.) мимо `ask_user`:
  - **Рубеж 1 — TOML Policy Engine (`--policy`, User tier `4 + priority/1000`).** Все инструменты
    вне `brief["allowed_tools"]` получают явное правило `[[rule]]` с `decision = "deny"` и высоким
    `priority` (например, `900`): `0.73.0` полностью исключает такой инструмент из реестра
    (`Tool "<name>" not found in registry.`), блокируя в том числе allowlisted shell-команды.
    Разрешённые пишущие и shell-инструменты получают `decision = "ask_user"`, чтобы каждый вызов
    проходил через ACP-подтверждение.
  - **Рубеж 2 — `session/request_permission`.** Сервер шлёт запрос с `options`
    (`proceed_always`, `proceed_once`, `cancel`) и `toolCall` (`toolCallId` формата
    `<tool_name>__<id>`, `status: "pending"`, `title`, `content` с `{type: "diff", path}` для
    правок, `locations: [{path}]`, `kind`). Клиент отвечает
    `{"outcome": {"outcome": "selected", "optionId": "proceed_once" | "cancel"}}`:
    - `gemini_worker.py` детерминированно одобряет (`proceed_once`) только инструменты из
      `brief["allowed_tools"]` (и для read-only роли — запись строго по каноническому пути
      `report_staging_path`, проверяемому по `locations` и `content[].path`) и отклоняет (`cancel`)
      все остальные;
    - `harness/orchestration/adapters/gemini.py` ставит запрос в
      `runtime_permissions.stage_request()` (`can_use_tool`) и возвращает решение оператора консоли
      обратно в ACP.
- **Настройка thinking/effort.** В `@google/gemini-cli` `0.73.0` отдельного CLI-флага для
  thinking/effort нет: параметры задаются через `modelConfigs.customOverrides` в
  `$GEMINI_CLI_HOME/.gemini/settings.json` или `<cwd>/.gemini/settings.json` в блоке
  `modelConfig.generateContentConfig.thinkingConfig` (`thinkingBudget` для Gemini 2.5,
  `thinkingLevel` для Gemini 3.x).
- **Контейнерная аттестация (ADR 0025).** В режиме `HARNESS_EXECUTOR=docker` адаптер
  `gemini_worker.py` сам эмитит в stdout совместимое событие
  `{"type": "system", "subtype": "init", "model": "<observed_model>"}` на основании
  `models.currentModelId` из ответа ACP `session/new`, поэтому хостовый парсер
  `container_attestation.py` сохраняет единый формат без ветвлений под конкретный runtime. Сетевые
  хосты Google API и переменные аутентификации (`GEMINI_API_KEY` и др.) остаются project-owned
  частью плана доступа.
- **Изоляция `test-author`.** Для Gemini используется внешний изолированный адаптер
  `harness/health/gemini_test_author.py` (по модели `codex_test_author.py`): Python-обёртка вызывает
  `gemini` без инструментов записи, валидирует JSON-предложение `{path, before, after, test_id}`
  против `test_paths` и `brief` и прогоняет тест через `isolated_runner`, не полагаясь на scoped
  hooks субагента.

## Подтверждённые факты live-spike (`@google/gemini-cli` `0.73.0`, 2026-12-12)

Проверка выполнена на установленном бинаре `@google/gemini-cli` `0.73.0` (Node.js, без TTY) с
локальным HTTP-приёмником (`GOOGLE_GEMINI_BASE_URL`) и изолированным `GEMINI_CLI_HOME`
(переменная задаёт родительский каталог для `.gemini/`, аналогично `HOME`):

1. **ACP, флаги и `thinkingConfig` (группа 1).** Подтверждены `initialize`, `session/new`,
   `session/prompt`, `session/update` (`agent_message_chunk`, `agent_thought_chunk`, `tool_call`,
   `tool_call_update`, `available_commands_update`, `usage_update`), `session/request_permission`
   (`proceed_once` записал файл, `cancel` заблокировал запись), `session/set_model`, работа без TTY
   (код `0`), доступ к каталогу из `--include-directories` через `read_file`, исключение
   `run_shell_command` из реестра по `--policy` (`decision = "deny"`) и передача
   `thinkingConfig.thinkingBudget: 1024` через `modelConfigs.customOverrides`. Фактический набор
   нативных инструментов: `read_file`, `write_file`, `replace`, `list_directory`, `grep_search`,
   `glob`, `run_shell_command`, `list_background_processes`, `read_background_output`, `web_fetch`,
   `google_web_search`, `write_todos`, `enter_plan_mode`, `invoke_agent`, `activate_skill`,
   `update_topic`.
2. **Discovery скиллов и ADR 0044 (группа 3).**
   - При одноимённом скилле в `.agents/skills` и `.gemini/skills` побеждает `.agents/skills` (в
     `systemInstruction` попадает только его описание, без дублирования), а CLI выводит предупреждение
     `Skill conflict detected: ... is overriding ...`; уникальные скиллы из `.gemini/skills` также
     загружаются. Это подтверждает единый `skill_root = ".agents/skills"` и необходимость учитывать
     вручную созданную `.gemini/skills` в `skill_session.py` и `publication.py`.
   - `disable-model-invocation: true` в `0.73.0` **не скрывает** описание скилла из стартового
     контекста и `gemini skills list` → `invocation_hides_metadata = False` (для отключения скиллов
     существует нативный механизм `skills.disabled` / `gemini skills disable <name>`).
   - Гипотеза **H4** ADR 0044 **опровергнута** для `0.73.0`: в linked worktree под
     `.harness/.sandboxes/worktrees/` с перенаправленной по `skip-worktree` ссылкой `.agents/skills`
     оба режима (`gemini -p` и `gemini --acp`) видят только профильный скилл, а при отсутствии
     ссылки в worktree скиллы не обнаруживаются вообще (без обхода родительских каталогов и main
     checkout) → `profile_isolation = ISOLATION_VERIFIED` для `@google/gemini-cli` `0.73.0`.
3. **Сессии `~/.gemini/`, песочница и проверка авторизации (группа 4).**
   - Сессии хранятся как append-only **JSONL** по пути
     `~/.gemini/tmp/<project_short_id>/chats/session-<YYYY-MM-DD>T<HH-MM>-<short-uuid>.jsonl`
     (привязка к репозиторию — через `~/.gemini/projects.json` и файл
     `~/.gemini/tmp/<project_short_id>/.project_root`). Строка `0` — заголовок
     `{sessionId, projectHash, startTime, lastUpdated, kind}`; обновления метаданных пишутся как
     `{"$set": {"lastUpdated": ...}}`. Записи с `"type": "gemini"` содержат `id`, `timestamp`,
     `model` и `tokens: {input, output, cached, thoughts, tool, total}`, но одна и та же запись с
     тем же `id` дописывается в JSONL повторно при смене статуса `toolCalls`: парсер
     `delivery_stats.gemini_usage()` обязан дедуплицировать сообщения по `id` (брать последнюю
     запись для каждого `id`), чтобы не умножать токены.
   - Настройки песочницы в `~/.gemini/settings.json`: `tools.sandbox` (boolean | string | object
     `{enabled, command, image, allowedPaths, networkAccess}`), `tools.sandboxAllowedPaths`
     (`string[]`), `tools.sandboxNetworkAccess` (`boolean`), `security.toolSandboxing` (`boolean`),
     `security.disableYoloMode` (`boolean`).
   - Подкоманды `gemini auth status` в `0.73.0` нет, а `gemini models -o json` возвращает код `0`
     даже без авторизации и не подходит для её проверки. Надёжная проверка авторизации без вызова
     модели — read-only проверка окружения и конфига (`GEMINI_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`,
     `GOOGLE_GENAI_USE_GCA`, `security.auth.selectedType` в `~/.gemini/settings.json`, наличие
     `~/.gemini/oauth_creds.json` / `google_accounts.json` для `oauth-personal`), а со стороны CLI —
     рукопожатие `gemini --acp` (`initialize` → `session/new` без `session/prompt`), которое при
     отсутствии авторизации немедленно возвращает JSON-RPC ошибку `-32000` без сетевого запроса к
     модели.

## Рассмотренные варианты

- **Гибрид (`stream-json` + `--policy` в `gemini_worker.py` и `--acp` в `gemini.py`)** —
  отклонён: требует поддерживать два разных протокола Gemini CLI, отдельный холодный старт на
  write-probe и зависит от выразительности TOML Policy Engine для ограничения записи ровно одним
  файлом `report_staging_path`.
- **Только headless `stream-json` + `--policy` в обоих адаптерах** — отклонён: лишает
  `harness/orchestration/adapters/gemini.py` паритета с `claude_code.py` по интерактивному
  подтверждению инструментов из консоли.
- **In-session субагент `.gemini/agents/test-author.md`** — отклонён: без подтверждённых scoped
  hooks на субагент невозможно гарантировать детерминированную изоляцию `test_paths`.
- **Расширение `container_attestation.py` на формат Gemini и встроенный пресет хостов** —
  отклонён: переносит runtime-специфику в хостовое ядро и размывает project-owned владение планом
  доступа.

## Операционные последствия

- Standalone-адаптер `gemini_worker.py` содержит stdlib JSON-RPC клиент без импорта пакета
  `harness` (как `codex_worker.py`) и проверяется в `orchestration.adapters` и `_WORKER_BINARIES`.
- Поскольку в `gemini --acp` `0.73.0` проектные `BeforeTool`/`AfterTool` hooks не запускаются,
  адаптеры не полагаются на `.gemini/settings.json` для защиты инструментов: запрет неразрешённых
  инструментов обеспечивается сгенерированным `--policy` (`decision = "deny"`), а точечный контроль
  путей и интерактивное подтверждение — обработчиком `session/request_permission`.
- При обновлении мажорной/минорной версии `@google/gemini-cli` следует повторно проверить
  формат `toolCallId`, поведение `BeforeTool` в `--acp`, `disable-model-invocation` и формат
  JSONL-сессий.
