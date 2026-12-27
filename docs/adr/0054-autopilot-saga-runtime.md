# Режим `auto_pilot` и единый Saga-движок в Rust `harness-runtime`

**Статус: PROPOSED (2026-12-23).** Результат `/grill-with-docs` (решения D0.1, D1=[3], D2=[3], D3=[3]).
Связано с [ADR 0043](0043-ticket-lifecycle-status-done.md),
[ADR 0047](0047-auto-resume-after-human-recovery.md),
[ADR 0052](0052-bugfix-route.md) и [ADR 0053](0053-release-model.md).

## Контекст системы

Проекту нужен режим `approval_policy = auto_pilot`, в котором оркестратор сам доводит эпик по
очереди тикетов до финального интеграционного PR в `base_branch`, оставляя человеку только решение
по финальному merge (и разбор срабатываний предохранителей). Сейчас state-machine переходов
размазана между Python-оркестрацией и двумя локальными заготовками в Rust:
`crates/state/src/executions.rs` (CAS-переходы с арендой и `audit`) и
`crates/engine/src/ops.rs` (откат контейнерных объектов `worker → sidecar → network`).

Из анализа `qf-studio/pilot` (лицензия BSL 1.1 — код не копируется, заимствуются только
концептуальные паттерны) выделены 9 применимых идей:

1. Аудит стадий (`execution_events`) и полоса этапов (`stage_strip`) с явным `Known=false` при отсутствии данных.
2. `Head-pinned merge` — merge PR тикета только при совпадении `head_sha` с проверенным (защита от `409`).
3. `Epic reconcile` + `veto_breaker` + `soft defer` для PR «в полёте».
4. Кросс-батч `platform_breaker` (корреляция инфраструктурных сбоев нескольких тикетов).
5. Защита цепочки автофиксов (`max_fix_chain_steps` и проверка доверенного источника).
6. Структурированное логирование с `redaction`, ротацией и перенаправлением в TUI (детали в [ADR 0055](0055-serilog-telemetry-and-coverage.md)).
7. Автотесты уровней логирования (защитные отказы не уходят в `Debug`).
8. Профили автономии `dev | stage | prod` и последовательный режим (`sequential`).
9. `Replay` событий выполнения и singleton-блокировка единственного экземпляра.

При этом модель ветвления `agent-harness-next` сохраняется: дочерние PR идут в
`integration/<service-or-team>`, а человек проверяет и мержит финальный PR в `base_branch`.

## Действующий контракт

### 1. Размещение `auto_pilot` (D1 = [3])

Демон и state-machine `auto_pilot` живут внутри Rust-процесса `harness-runtime serve`, рядом с
единственным writer'ом транзакционного SQLite-store и hash-chained аудитом (`audit.rs`).

### 2. Единый журналируемый Saga-движок (D2 = [3])

В `harness-runtime` вводится единая журналируемая таблица/движок `saga_steps` с ключами
идемпотентности и строгой классификацией шагов на `reversible`, `compensatable` и `pivot`
(точка невозврата, после которой допускается только forward-recovery или явный revert-PR, а не
«откат БД»). Таблица `executions` сохраняется как тонкий слой совместимости над `saga_steps`.

На единый Saga-движок переводятся сразу все 7 контуров:

1. `epic_autopilot` — `intake → sort_deps → run_ticket[] → epic_reconcile → open_integration_pr → await_human_merge` (`pivot`: merge `pr::ticket → integration/*`).
2. `ticket_batch` — `plan → worktree → implement → review → qa → push → open_pr → merge_ticket_pr → close_ticket` (`pivot`: `push` / создание PR).
3. `container_launch` — обобщение `ops.rs` (`create_network → start_sidecar → start_worker → attach → teardown`), все шаги `compensatable`, teardown «осиротевших» объектов после краша.
4. `merge_rebase` — `fetch_tip → rebase → delta_check → push_with_lease → merge_if_sha_matches → verify_closed` (`head-pinned merge`, `pivot`: успешный merge).
5. `qa_run` — `prepare_env → build_bundle → run_stages[] → collect_evidence → cleanup`, все шаги `compensatable`.
6. `release_cut` — `collect_fragments → bump_version → full_qa → release_pr → tag → sync_prs[]` (`pivot`: публикация тега `vX.Y.Z`).
7. `recovery` — `paused → diagnosing → compensating → rewound | resumed_auto | manual_hold` (`pivot`: запечатанная запись `pause`/`auto_stop`).

### 3. Декларативный блок `autopilot_policy` (D3 = [3])

В `.harness/orchestration.json` добавляется декларативная секция `autopilot_policy`, валидируемая
единообразно схемой, Python `config.py` и Rust `policy.rs`:

- `profile`: `dev | stage | prod`;
- `on_ticket_failure`;
- `auto_accept_risk_triggers`;
- `max_fix_chain_steps`;
- `veto_breaker_threshold`;
- `platform_breaker`;
- `final_pr_mode`;
- `budget_ceiling`.

Значение `auto_pilot` добавляется в `APPROVAL_POLICIES` (`harness/orchestration/contract.py`).

## Операционные последствия

- Внешние побочные эффекты после `pivot` всегда требуют ключей идемпотентности и forward-recovery.
- Прямой авто-merge финального интеграционного PR в `base_branch` запрещён.
- Необходимо сохранить `unsafe_code = "forbid"` в `native/harness-runtime/Cargo.toml` и
  минимальное число внешних зависимостей.
- Код `qf-studio/pilot` не заимствуется напрямую; реализации пишутся с нуля по принятому контракту.

## Отклонённые варианты

- **Оркестрация `auto_pilot` только в Python.** Не даёт единого writer'а, устойчивости к крашам и
  общего журнала `saga_steps` с `harness-runtime serve`.
- **Точечные независимые мини-саги в отдельных контурах.** Сохраняет дублирование логики отката
  (как сейчас между `executions.rs` и `ops.rs`) и расхождение контрактов компенсации.
- **Копирование кода из `qf-studio/pilot`.** Недопустимо из-за лицензии BSL 1.1 и иной модели
  ветвления (PR напрямую в `main` без `integration/*`).
