# Единый ACP-транспорт для адаптеров Gemini CLI и изоляция test-author

**Статус: ACCEPTED (2026-12-12).** Задача #1445; реализация — тикеты #1446, #1448–#1452 эпика
#1444. Фиксирует целевой транспортный контракт адаптеров Google Gemini CLI
(`harness/adapters/gemini_worker.py` и `harness/orchestration/adapters/gemini.py`), контейнерную
аттестацию (ADR 0025), границу изоляции `test-author` и подтверждённые факты `@google/gemini-cli`
`0.73.0`.

## Контекст системы

Харнесс поддерживает два вида адаптеров на примере Claude: standalone stdlib-адаптер
`.harness/adapters/<runtime>_worker.py` для supervised-, detached- и Docker-запусков (ADR 0022,
ADR 0025) и наблюдаемый адаптер `harness/orchestration/adapters/<runtime>.py` с интерактивным
подтверждением инструментов через консоль (`runtime_permissions.py`).

В `@google/gemini-cli` `0.73.0` флаг `--allowed-tools` объявлен устаревшим в пользу TOML Policy
Engine (`--policy`), headless-вызов `gemini -p --output-format stream-json` работает как
одноразовый промпт без двунаправленного ввода, а интерактивный протокол с обратным вызовом
`session/request_permission` реализован поверх NDJSON JSON-RPC 2.0 по `stdio` в режиме
`gemini --acp`. Для субагентов `.gemini/agents/*.md` не подтверждены scoped hooks, способные
жёстко ограничить запись зоной `test_paths` для `test-author`.

## Действующий контракт

Ниже описан целевой контракт, который реализуют дочерние тикеты эпика `#1444` (в ветке `#1445`
модули адаптеров ещё не созданы):

- **Единый ACP-транспорт (`@google/gemini-cli` `0.73.0`).** Оба адаптера —
  `harness/adapters/gemini_worker.py` и `harness/orchestration/adapters/gemini.py` — будут запускать
  `gemini --acp` (`--experimental-acp` устарел) по NDJSON JSON-RPC 2.0 через `stdin`/`stdout` без
  TTY, передавая `-m <model>`, `--policy <generated.toml>` и при необходимости
  `--include-directories <dir>` и `--skip-trust`:
  - `initialize` (`protocolVersion: 1`, `clientCapabilities: {}`) возвращает `protocolVersion`,
    `authMethods`, `agentInfo` (`name: "gemini-cli"`, `version: "0.73.0"`) и `agentCapabilities`.
  - `session/new` (`{"cwd": "<worktree>", "mcpServers": []}`) возвращает `sessionId`, `modes`
    (`availableModes`, `currentModeId`) и `models` (`availableModels`, `currentModelId`); `cwd` в
    ответе не дублируется. Адаптер сверяет `models.currentModelId` с `brief["resolved_model"]`;
    смена модели доступна через `session/set_model` (`{"sessionId", "modelId"}`).
  - Проверка записи через `worker_write_probe.py` выполняется в той же ACP-сессии до промпта задачи.
  - `session/prompt` (`{"sessionId", "prompt": [{"type": "text", "text": "..."}]}`) возвращает
    `stopReason`, `usage` (`inputTokens`, `outputTokens`, `cachedReadTokens`, `thoughtTokens`,
    `totalTokens`) и `_meta.quota`.
  - Уведомления `session/update` несут типы `agent_message_chunk`, `agent_thought_chunk`,
    `tool_call`, `tool_call_update`, `available_commands_update`, `usage_update`. В allowlisted
    `harness-event` транслируются только безопасные события; `agent_thought_chunk` и сырые аргументы
    инструментов отбрасываются.
- **Двухуровневый контроль прав без bypass.** Флаги `--yolo` и `--approval-mode yolo` запрещены.
  Оба уровня защиты обязательны совместно: в `gemini --acp` `0.73.0` проектные hooks `SessionStart`,
  `BeforeTool` и `AfterTool` не вызываются (срабатывают только `AfterAgent` и `SessionEnd`), а при
  `decision = "ask_user"` простые read-only shell-команды (подтверждено на `echo`) выполняются без
  `session/request_permission`:
  - **TOML Policy Engine (`--policy`, User tier `4 + priority/1000`).** Инструменты вне
    `brief["allowed_tools"]` получают `[[rule]]` с `decision = "deny"` и высоким `priority`
    (например, `900`): `0.73.0` исключает такой инструмент из реестра
    (`Tool "<name>" not found in registry.`). Разрешённые инструменты, действия которых проверяют hooks
    проекта, получают `decision = "ask_user"`: запись, оболочка, `read_file` и поиск. Правило
    `run_shell_command` содержит ещё `argsPattern = "command"`: без шаблона аргументов Gemini CLI сам
    выполняет команды, которые считает безопасными (`cat`, `git status`), а с шаблоном спрашивает о
    каждой.
  - **`session/request_permission`.** Сервер присылает `options` (`proceed_always`, `proceed_once`,
    `cancel`) и `toolCall` (`toolCallId` формата `<tool_name>__<id>`, `status: "pending"`, `title`,
    `content` с `{type: "diff", path, oldText, newText}` для правок, `locations: [{path}]`, `kind`).
    Поля `rawInput` в запросе нет. Команда оболочки — это `title`, а её каталог стоит в начале текста
    `content`: `[in <dir_path>]` или `[current working directory <cwd>]`. Без этого текста `title`
    остаётся подписью, и запрос отклоняется. Поиск описывает только `title`:
    `'<шаблон>' in <маска> within <каталог>`. Клиент отвечает
    `{"outcome": {"outcome": "selected", "optionId": "proceed_once" | "cancel"}}`:
    - `gemini_worker.py` одобряет (`proceed_once`) только инструменты из `brief["allowed_tools"]` (а
      для read-only ролей — запись строго по каноническому `report_staging_path` из `locations` и
      `content[].path`), которые к тому же разрешило ядро hooks проекта (ADR 0059), и отклоняет
      (`cancel`) остальные. Причину отказа получают журнал и события worker-а, модель — только сам
      отказ: протокол её не передаёт;
    - `harness/orchestration/adapters/gemini.py` пользуется той же политикой и тоже сначала спрашивает
      ядро hooks. Чтение, поиск и команду, которая только показывает (`cat`, `git status`), он после
      этого одобряет сам, как раньше делала сама Gemini CLI. Остальные запросы он передаёт в
      `runtime_permissions.stage_request()` (`can_use_tool`) и возвращает решение оператора в ACP.
- **Настройка thinking/effort.** Отдельного CLI-флага в `0.73.0` нет: параметры передаются через
  `modelConfigs.customOverrides[].modelConfig.generateContentConfig.thinkingConfig` в
  `$GEMINI_CLI_HOME/.gemini/settings.json` или `<cwd>/.gemini/settings.json` (`thinkingBudget` для
  Gemini 2.5, `thinkingLevel` для Gemini 3.x).
- **Контейнерная аттестация (ADR 0025).** При `HARNESS_EXECUTOR=docker` адаптер
  `gemini_worker.py` будет эмитить в stdout событие
  `{"type": "system", "subtype": "init", "model": "<observed_model>"}` из `models.currentModelId`
  ответа `session/new`, сохраняя единый формат хостового `container_attestation.py`. Хосты Google
  API и переменные аутентификации (`GEMINI_API_KEY` и др.) остаются в project-owned плане доступа.
- **Изоляция `test-author`.** Для Gemini будет использоваться внешний изолированный адаптер
  `harness/health/gemini_test_author.py` (по модели `codex_test_author.py`): обёртка запускает
  `gemini` без инструментов записи, валидирует JSON `{path, before, after, test_id}` против
  `test_paths` и `brief` и прогоняет тест через `isolated_runner`. Флаг `--mutant-ref <finding_ref>`
  обёртка передаёт runner дословно, а недопустимую ссылку отклоняет до запуска `gemini`; предложение,
  которое ослабляет Python-тест, получает `test_weakened` (ADR 0054, раздел 6).

## Рассмотренные варианты

- **Гибрид (`stream-json` + `--policy` в `gemini_worker.py` и `--acp` в `gemini.py`)** — отклонён:
  вынуждает поддерживать два протокола Gemini CLI, отдельный холодный старт на
  `worker_write_probe.py` и зависит от выразительности TOML Policy Engine для ограничения записи
  одним файлом `report_staging_path`.
- **Только headless `stream-json` + `--policy` в обоих адаптерах** — отклонён: лишает
  `harness/orchestration/adapters/gemini.py` паритета с `claude_code.py` по интерактивному
  подтверждению инструментов из консоли.
- **In-session субагент `.gemini/agents/test-author.md`** — отклонён: без scoped hooks нельзя
  детерминированно гарантировать изоляцию `test_paths`.
- **Расширение `container_attestation.py` на формат Gemini и встроенный пресет хостов** — отклонён:
  переносит runtime-специфику в хостовое ядро и нарушает project-owned владение планом доступа.

## Операционные последствия

- **Проверки поставки.** Standalone-адаптер `gemini_worker.py` не импортирует пакет `harness` (как
  `codex_worker.py`); его контрольная сумма и наличие бинаря `gemini` проверяются проверками
  `orchestration.adapters` и `_WORKER_BINARIES` в `harness/health/checks/orchestration.py`.
- **Подтверждённые факты live-spike (`@google/gemini-cli` `0.73.0`, 2026-12-12, локальный
  HTTP-приёмник `GOOGLE_GEMINI_BASE_URL` и изолированный `GEMINI_CLI_HOME`, где переменная задаёт
  родительский каталог для `.gemini/`):**
  - **ACP и флаги:** подтверждены `initialize`, `session/new`, `session/prompt`, `session/update`,
    `session/request_permission` (`proceed_once` записал файл, `cancel` заблокировал запись),
    `session/set_model`, работа без TTY (`exit 0`), `--include-directories` (чтение файла вне
    `cwd`), исключение `run_shell_command` из реестра через `--policy` (`decision = "deny"`),
    передача `thinkingBudget: 1024` на `gemini-2.5-pro` и `thinkingLevel: "LOW"` на
    `gemini-3-flash-preview`. Под `--policy` с `decision = "ask_user"` без флага `--sandbox`
    команда `echo` выполнилась без `session/request_permission`, а `python3 -c` запросила
    подтверждение.
  - **Discovery скиллов и ADR 0044:** при конфликте имён `.agents/skills` перекрывает
    `.gemini/skills` без дублирования в `systemInstruction` (с предупреждением `Skill conflict
    detected`), а уникальные скиллы в `.gemini/skills` также загружаются — это подтверждает единый
    `skill_root = ".agents/skills"` и учёт вручную созданной `.gemini/skills` в `skill_session.py`
    и `publication.py`. Флаг `disable-model-invocation: true` в `0.73.0` не скрывает метаданные
    (`invocation_hides_metadata = False`; нативное отключение — `skills.disabled` / `gemini skills
    disable`). Гипотеза **H4** ADR 0044 опровергнута: в linked worktree под
    `.harness/.sandboxes/worktrees/` оба режима (`-p` и `--acp`) видят только локальный
    `.agents/skills` worktree и не подтягивают скиллы main checkout (`profile_isolation =
    ISOLATION_VERIFIED` для `0.73.0`).
  - **Сессии `~/.gemini/`, песочница и авторизация:** сессии пишутся как append-only JSONL в
    `~/.gemini/tmp/<project_short_id>/chats/session-<YYYY-MM-DD>T<HH-MM>-<short-uuid>.jsonl`
    (связка с репозиторием — `~/.gemini/projects.json` и `.project_root`); записи `"type":
    "gemini"` содержат `id`, `timestamp`, `model` и `tokens: {input, output, cached, thoughts,
    tool, total}`, но повторяются с тем же `id` при обновлении `toolCalls` (в контрольном прогоне
    14 строк на 8 уникальных `id`, сумма `input` без дедупликации 950 вместо 550), плюс пишутся
    патчи `{"$set": ...}`. Настройки песочницы в `~/.gemini/settings.json`: `tools.sandbox`
    (boolean | string | `{enabled, command, image, allowedPaths, networkAccess}`),
    `tools.sandboxAllowedPaths`, `tools.sandboxNetworkAccess`, `security.toolSandboxing`,
    `security.disableYoloMode`. Подкоманды `gemini auth status` нет, а `gemini models -o json`
    возвращает код `0` без авторизации; проверка авторизации без вызова модели опирается на
    read-only проверку env/конфига (`GEMINI_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`,
    `GOOGLE_GENAI_USE_GCA`, `security.auth.selectedType`, `oauth_creds.json`/`google_accounts.json`)
    и на рукопожатие `gemini --acp` (`initialize` → `session/new` без `session/prompt`, код ошибки
    `-32000` при отсутствии учётных данных).
- **Проверка 2026-12-30 (#1696).** Код `gemini_worker.py` прогнан с настоящим `0.74.1` и подставной
  моделью: проверка записи, обычные команды и правки проходят, `git reset --hard`, команда в чужом
  каталоге и запись в `.claude/hooks/` отклоняются. Прежний адаптер ждал `rawInput` и с настоящим CLI
  отклонил бы уже проверку записи. Форма запроса у `0.73.0` и `0.74.1` одинаковая.
- **Граница актуальности.** Остальные выводы относятся к `@google/gemini-cli` `0.73.0` (OAuth-вход
  против живого Google API в спайке не проверялся). При переходе адаптеров на новую версию CLI
  мейнтейнер повторяет чеклист live-spike `#1445` до обновления кода.
