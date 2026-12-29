# Serilog-подобное логирование, телеметрия и сквозное покрытие кода

**Статус: PROPOSED (2026-12-23).** Результат `/grill-with-docs` (решения D4=[1], D5.4=[1], D5.5).
Связано с [ADR 0054](0054-autopilot-saga-runtime.md) и
[ADR 0056](0056-telemetry-log-viewer-ui.md).

## Контекст системы

В `native/harness-runtime/Cargo.toml` сейчас нет структурированного крейта логирования (вывод в
`main.rs` идёт через `eprintln!`), а в Python (`harness/orchestration`, `harness/console/backend`)
используется точечный `logging.getLogger(__name__)` без единой схемы конфигурации, redaction и
локального хранилища. В результате при сложных сценариях и в будущем `auto_pilot` невозможно
централизованно видеть, какие шаги выполняются и где происходят молчаливые сбои.

## Действующий контракт

### 1. Единый конфиг `"logging"` в стиле Serilog / ASP.NET (D4 = [1], D5.4 = [1])

В `.harness/orchestration.json` вводится секция `"logging"`, валидируемая JSON-схемой, Python
`config.py` и Rust `policy.rs`:

- `minimum_level.default`: по умолчанию `"Information"`;
- `minimum_level.override`: фильтрация по наиболее длинному совпавшему префиксу `source_context`;
  по умолчанию `"Debug"` для `harness.runtime.saga` и `harness.runtime.autopilot`, `"Warning"` для
  шумных внутренних циклов и IPC;
- уровни повторяют Serilog: `Verbose`, `Debug`, `Information`, `Warning`, `Error`, `Fatal`;
- `enrich`: `saga_id`, `step_id`, `epic_id`, `batch_id`, `dispatch_id`, `ticket`, `correlation_id`;
- `redact_secrets`: вырезание секретов выполняется **до** попадания события в любой sink;
- `write_to`: выбор активных sink'ов и параметров ротации (`max_size`, `max_age`, `retained_files`,
  `retention_days`, `max_rows`).

### 2. Локальные sink'и и разделение с `audit`

Все события приводятся к единой структурированной схеме (CLEF/JSONL: `timestamp`, `level`,
`source_context`, `message_template`, `rendered`, `properties`, `correlation_id`, `saga_id`,
`step_id`, `exception`) и пишутся в два локальных sink'а без Seq/OTLP в этой итерации:

1. Rotating JSONL/CLEF в `.harness/.sandboxes/logs/` (с учётом `redirect_in_tui`, чтобы не ломать
   терминальную разметку Textual).
2. Таблица `telemetry_logs` в SQLite с кольцевым ограничением (`retention_days` / `max_rows`).

Высокочастотные логи **не** попадают в криптографическую hash-chained таблицу `audit`
(`crates/state/src/audit.rs`).

### 3. Сквозное покрытие всего кода и автотесты уровней (D5.5)

Логирование и телеметрия охватывают всю кодовую базу, а не только `auto_pilot` и Saga:

- все крейты `native/harness-runtime/crates/*` (с соблюдением `unsafe_code = "forbid"`);
- `harness/orchestration/*`;
- `harness/console/backend/*`;
- CLI-команды и обработчики ошибок.

Каждый модуль использует иерархический `source_context` (совместимый с `minimum_level.override`).
Обязательны автотесты уровней (`logging_levels`, по идее из `qf-studio/pilot`), гарантирующие, что
молчаливые отключения и ошибки защитных проверок логируются на `Warning`/`Error`, а не прячутся на
`Debug`.

## Операционные последствия

- Веб-консоль (`/ws`) и TUI читают и стримят события напрямую из `harness-runtime`.
- При переходе в TUI прямой вывод логов в `stdout`/`stderr` подавляется (`redirect_in_tui`).
- Подключение внешних коллекторов (Seq / OTLP) отложено до отдельного решения, чтобы не раздувать
  зависимости `native/harness-runtime/Cargo.toml` на первом этапе.

## Отклонённые варианты

- **Запись всех логов в `audit`.** Раздувает и замедляет крипто-цепочку доказательств.
- **Обязательный Seq/OTLP уже в первой итерации.** Добавляет сетевые зависимости и эксплуатационную
  сложность до появления базовой локальной телеметрии.
- **Уровень `Debug` для всего кода по умолчанию.** Быстро засоряет кольцевой буфер `telemetry_logs`.
