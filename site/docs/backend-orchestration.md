# Backend-оркестрация {#backend-}

Capability `backend-orchestration` раздаёт задачу независимым ролям и даёт отдельную проверку их работы. Она расширяет `engineering-suite`. Управляющая сессия, coordinator, планирует работу и ведёт её по выбранной политике согласования. Роли не выбирают себе модель и не мержат PR.

## Выберите задачу {#choose-task}

- <span id="1"></span><span id="2-harnessorchestrationjson"></span><span id="_3"></span><span id="preflight"></span><span id="tool-policy-context-budget-brief"></span><span id="attention-approval-ttl-extensions"></span>[Включить и настроить](guides/orchestration/setup.md).
- <span id="access_policy-runtime_access"></span><span id="docker"></span><span id="worker"></span><span id="qa-git-publish"></span>[Подготовить доступ и контейнер](guides/orchestration/access.md).
- <span id="discovery-context-context-package"></span>[Подготовить контекст роли](guides/orchestration/context.md).
- <span id="_4"></span><span id="3-batch"></span><span id="4-coordinator-cli-lifecycle"></span><span id="5-adapter"></span><span id="6-pilot"></span>[Запустить batch и принять отчёт](guides/orchestration/run.md).
- <span id="retry-abandon"></span><span id="approval_policy-auto"></span><span id="approval-digest"></span><span id="idempotency-read-only-retry"></span><span id="context-pressure"></span><span id="attention-state"></span>[Выбрать решение или повтор](guides/orchestration/decisions.md).
- <span id="_5"></span><span id="batch"></span><span id="model-self-report-dispatch-watchdog"></span><span id="ledger-report-complete-ledger-release-lock"></span><span id="lifecycle-runtime-store"></span><span id="dispatch-telemetry"></span><span id="checkpoint-worker-session"></span>[Проверить состояние и диагностику](guides/orchestration/operations.md).
- <span id="clean-room-qa-lane"></span>[Выполнить чистый QA](guides/orchestration/qa.md).
- <span id="integration-accounting-publish"></span><span id="advisory-tool-call"></span>[Опубликовать candidate и подготовить PR](guides/orchestration/publish.md).
- <span id="_8"></span><span id="batch-recovery"></span>[Восстановить остановленную работу](guides/orchestration/recovery.md).
- [Проверить, какие скиллы видит worker](runtime-discovery.md).

## Настройте правила {#settings}

Файл `.harness/orchestration.json` задаёт, кто работает и по каким правилам:

- [Обзор файла](getting-started/settings/orchestration/index.md): обязательные поля и порядок настройки;
- [Роли и транспорт](getting-started/settings/orchestration/roles.md): какая модель выполняет каждую роль;
- [Политики](getting-started/settings/orchestration/policies.md): кто согласует шаги и сколько повторов допустимо;
- [Политика доступа](getting-started/settings/orchestration/access.md): команды, сеть и кэши worker;
- [Верификация](getting-started/settings/orchestration/verification.md): какие проверки запускает QA.

## Кто задаёт правила {#_1}

Coordinator применяет правила из установленного `.harness/orchestration/playbook.md`.
Manifest-файлы в `roles/` задают границы ролей. Проектный `orchestration.json` выбирает назначения,
проверки и политики в этих границах. Runtime adapter передаёт ролям утверждённые задания.

[`/implement`](skills/implement.md) ведёт порядок `architect → developer → code-review → qa → publish`.
Если в `.harness/project.json` включена [мутационная проверка](guides/mutation-qa.md)
(`quality_metrics.mutation.mode` равен `advisory` или `blocking`), между `qa` и `publish` добавляется
фаза `mutation-qa`. Другой порядок этапов задают в [своём pipeline](guides/custom-flows.md).

Bugfix batch (`batch create --kind bugfix`) начинает не с архитектора, а с роли `diagnostician`:
она коммитит воспроизводящий тест, координатор проверяет командой `batch red-test`, что тест падает на
базе, и только принятое решение `confirm-cause` открывает dispatch developer. Без человека причину
подтверждает только `batch auto-decide --ticket-rca-file` при автоматической политике, если это не
hotfix и причина в отчёте совпала с RCA тикета.

`approval_policy` решает, как принимать отчёт роли. Обычно агент открывает PR только после отдельного
подтверждения, а мерж делает человек. При `auto_pilot` Autopilot сам открывает PR и сливает PR
тикетов в `integration/*`, но слияние в базовую ветку остаётся за человеком.

## Автоматизация и наблюдение {#automation}

- [Autopilot](guides/orchestration/decisions.md#autopilot) проводит очередь тикетов эпика до
  финального PR без согласования каждого шага.
- [Saga](guides/orchestration/recovery.md#saga) хранит шаги длинной операции: где она остановилась и
  что ещё можно отменить.
- [Вкладка «Логи»](guides/orchestration/operations.md#logs) показывает события runtime в реальном
  времени, а [журнал и телеметрия](guides/orchestration/operations.md#telemetry) хранят их на диске.
- [Команды на события сессии](guides/orchestration/operations.md#runtime-events) запускают ваши
  скрипты, когда агент начинает или заканчивает работу.
- [Профиль ресурсов в worktree](runtime-discovery.md#worktree-profiles) сужает набор скиллов, правил и
  агентов для одной ветки, а [снимки ресурсов](runtime-discovery.md#resource-snapshots) закрепляют их
  содержимое.

## Что устанавливается {#_2}

- `.harness/orchestration/roles/`: manifest-файлы ролей и общий контракт.
- `.harness/orchestration/playbook.md`: порядок работы и правила передачи заданий.
- `.harness/orchestration/pilot.md`: наблюдение за первыми batch.
- `.harness/orchestration/coordinator.py`: CLI для batch, dispatch, approval и report.
- `.harness/orchestration.json`: настройки проекта.

После миграции runtime на Rust хранит рабочие записи в `.harness/orchestration/state/runtime.db`.
Python читает и меняет их через протокол runtime. Пути вида `reports/<id>.json` обозначают
логические записи, а не JSON-файлы для ручной правки. Читайте и меняйте их через CLI.
Локальное состояние не попадает в Git. Coordinator очищает его только отдельным решением.

## Язык и доказательства {#language-evidence}

Языковые правила [Technical English](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/rules/technical-english.md) и
[Technical Russian](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/rules/technical-russian.md) лежат в `.claude/rules/`: Claude Code загружает их
сам, а промпт каждого воркера называет их вместе с контрактом роли.
Передачу между ролями, checkpoint и state evidence роли пишут на английском. Completion report для
coordinator роль пишет на русском с `"report_language": "ru"`. Команды, пути и SHA не переводите.

Токены считаются только по наблюдаемой telemetry провайдера или runtime, с указанием источника.
Оценка роли не заменяет отсутствующую telemetry. Значения секретов не попадают в конфиг, brief и report.

## С чего начать {#start-here}

Для первого запуска пройдите по порядку четыре первых пункта раздела [«Выберите задачу»](#choose-task).
Чтобы выбрать значения вместе с агентом, используйте [стартовый промпт настройки](getting-started/settings/orchestration/index.md#agent-setup).

## Смотрите также {#see-also}

- [/implement](guides/implement.md): как запустить весь путь одной командой.
- [Flow: обзор и устройство](guides/custom-flows.md): как добавить роль или поменять порядок этапов.
- [Мутационный QA](guides/mutation-qa.md): как проверить, что тесты ловят ошибки.
- [Context Package и управление контекстом](concepts/context.md): что попадает в сессию агента и почему это важно.
- [Веб-консоль](demo/index.md): конвейер, решения и логи на одном экране.
- [Глоссарий](reference/glossary.md): значения терминов batch, dispatch, brief и candidate.
