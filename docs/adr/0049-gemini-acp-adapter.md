# Единый ACP-транспорт для адаптеров Gemini CLI и изоляция test-author

**Статус: PROPOSED (2026-12-12).** Фиксирует транспортный контракт внешних адаптеров Google
Gemini CLI (`harness/adapters/gemini_worker.py` и `harness/orchestration/adapters/gemini.py`),
аттестацию в контейнерном исполнителе (ADR 0025) и границу изоляции `test-author` для Gemini.

## Контекст системы

Харнесс поддерживает два вида внешних адаптеров на примере Claude: standalone stdlib-адаптер
`.harness/adapters/<runtime>_worker.py` для supervised-, detached- и Docker-запусков (ADR 0022,
ADR 0025) и наблюдаемый адаптер `harness/orchestration/adapters/<runtime>.py` с интерактивным
подтверждением инструментов через консоль (`runtime_permissions.py`).

В Google Gemini CLI (`@google/gemini-cli`) флаг `--allowed-tools` объявлен deprecated в пользу
TOML Policy Engine (`--policy`), headless-вызов `gemini -p --output-format stream-json` работает
как одноразовый промпт без двунаправленного `input-format stream-json` и отдаёт
`{"type": "init", "model": ...}` вместо `{"type": "system", "subtype": "init"}`, а интерактивный
протокол с обратным вызовом `session/request_permission` реализован поверх JSON-RPC 2.0 по `stdio`
в режиме `gemini --acp`. Кроме того, для субагентов `.gemini/agents/*.md` не подтверждена
поддержка scoped hooks, способных жёстко ограничить зону записи `test_paths` для `test-author`.

## Действующий контракт

- **Единый ACP-транспорт.** Оба адаптера — `harness/adapters/gemini_worker.py` и
  `harness/orchestration/adapters/gemini.py` — запускают Google Gemini CLI в режиме `gemini --acp`
  (JSON-RPC 2.0 по `stdio`): проходят `initialize` → `session/new` (с проверкой модели и `cwd`),
  выполняют нативную проверку записи (`worker_write_probe.py`) в той же сессии до промпта задачи,
  запускают `session/prompt` и транслируют `session/update` в allowlisted `harness-event`.
- **Контроль прав без bypass.** Флаг `--yolo` и аналогичные обходы подтверждений запрещены.
  Оба адаптера передают сгенерированную политику `--policy` (defense in depth), а в обработчике
  `session/request_permission`:
  - `gemini_worker.py` детерминированно одобряет только вызовы инструментов из `brief["allowed_tools"]`
    (и для read-only роли — запись ровно по пути `report_staging_path`) и отклоняет остальные;
  - `harness/orchestration/adapters/gemini.py` ставит запрос в `runtime_permissions.stage_request()`
    (`can_use_tool`) и возвращает решение оператора консоли обратно в ACP.
- **Контейнерная аттестация (ADR 0025).** В режиме `HARNESS_EXECUTOR=docker` адаптер
  `gemini_worker.py` сам эмитит в stdout совместимое событие
  `{"type": "system", "subtype": "init", "model": "<observed_model>"}` на основании ответа ACP
  `session/new`, поэтому хостовый парсер `container_attestation.py` сохраняет единый формат без
  ветвлений под конкретный runtime. Сетевые хосты Google API и переменные аутентификации
  (`GEMINI_API_KEY` и др.) остаются project-owned частью плана доступа.
- **Изоляция `test-author`.** Для Gemini используется внешний изолированный адаптер
  `harness/health/gemini_test_author.py` (по модели `codex_test_author.py`): Python-обёртка
  вызывает `gemini` без инструментов записи, валидирует JSON-предложение
  `{path, before, after, test_id}` против `test_paths` и `brief` и прогоняет тест через
  `isolated_runner`, не полагаясь на scoped hooks субагента.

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

- Стабильность всех режимов Gemini-воркера (supervised, detached, Docker) зависит от контракта
  `gemini --acp`: перед переводом ADR в `ACCEPTED` обязателен live-spike на установленном бинаре
  `@google/gemini-cli` для проверки `initialize`/`session/new`/`session/prompt`/
  `session/request_permission`, проброса модели, thinking/effort, `--policy` и работы без TTY в
  контейнере.
- Standalone-адаптер `gemini_worker.py` содержит stdlib JSON-RPC клиент без импорта пакета
  `harness` (как `codex_worker.py`) и проверяется в `orchestration.adapters` и `_WORKER_BINARIES`.
