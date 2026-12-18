# Маршрут bugfix: отдельная машина стадий batch

**Статус: ACCEPTED (2026-12-17). Разделы 4 и 6 частично заменены ADR 0053.** Эпик #1531,
спецификация `docs/tasks/issue-1531-bugfix-route/issue-1531-bugfix-route.md`. Дополняет [ADR 0023](0023-incremental-verification.md) (поправка
2026-12-17) и [ADR 0026](0026-harness-next-consolidation.md) (Release Gate, раздел 4).

## Контекст системы

Баг-тикет проходил общий маршрут `/implement` или `/fast-implement`. Цепочка batch всегда
начиналась с architect: coordinator не создаёт coding dispatch без принятого отчёта architect.
Для бага с готовым RCA (`rca::done`) архитектор повторял уже выполненный анализ. Ни один маршрут не
доказывал, что исправление закрывает именно воспроизведённый баг. Цель слияния бралась только из
эпика или `base_branch`, `CHANGELOG.md` вручную заполнял релизный PR, а QA пары в `integration/*`
знал только выборы `full` и `ticket-diff`.

## Действующий контракт

### 1. Тип batch и стадии

`batch create --kind bugfix` создаёт batch bugfix. Его стадии идут в порядке `diagnose →
confirm-cause → developer → code-review → changelog → qa → publish → release-gate`; стадия
`release-gate` есть только у hotfix. Стадии задаёт отдельная машина переходов рядом с Batch
lifecycle. Batch lifecycle (`planned`, `active`, `blocked`, `completed`, удаление и purge по
ADR 0048) у batch bugfix общий с остальными batch. Стадия идёт только вперёд; rewind возвращает её
только на `diagnose` или `developer` и записывается в аудит. Runtime store переходит на схему `v9`,
а словари стадий в Rust и Python совпадают.

### 2. Diagnostician вместо architect

Первая роль batch bugfix — `diagnostician`. Она переносит RCA тикета с `rca::done` или проходит
фазы `/diagnosing-bugs`, затем пишет воспроизводящий тест (`red_test`) только в путях тестов.
Coordinator принимает отчёт, только если `red_test` падает на base SHA. Для batch bugfix coding
dispatch требует принятой стадии `confirm-cause` вместо принятого architect. Для остальных batch
правило об обязательном architect не меняется.

### 3. Подтверждение причины

При `approval_policy: auto` стадия `confirm-cause` проходит без человека, если `red_test` красный на
base SHA и root cause совпадает с root-узлом RCA тикета. Для hotfix и при любой другой политике
причину подтверждает человек.

### 4. Цель, версия и CHANGELOG

Цель batch определяет метка тикета: `type::hotfix` ведёт в `base_branch`, `type::bug` — в
integration-ветку эпика. Смена цели меняет метку и требует подтверждения человека. Баг без эпика
становится дочерним тикетом эпика выбранной integration-ветки. Стадия `changelog` выполняется до QA,
поэтому её коммит входит в проверенный candidate. Hotfix поднимает patch в `harness/VERSION` и пишет
секцию `## [X.Y.Z+1]`. Баг в `integration/*` пишет в секцию Target Version эпика; без неё batch не
создаётся.

### 5. QA и пара

QA batch bugfix по умолчанию использует выбор `ticket-impact` (поправка ADR 0023), а по требованию
человека — `full`. Пару в `integration/*` подтверждает `ticket-impact`. Пару hotfix в `base_branch`
подтверждает только полный прогон — полный CI или `integration local-qa`.

### 6. PR и Sync-PR

Маршрут заканчивается на publish; PR открывает `/to-pull-requests` с целью из batch. После
подтверждённого merge hotfix `/to-pull-requests` предлагает Sync-PR (`pr::sync`) из `base_branch`
в каждую открытую `integration/*`. Каждый PR открывается только после отдельного «да» человека,
merge остаётся ручным.

### Поправка 2026-12-17 (ADR 0053): цель hotfix, версия и Sync-PR

Модель релизов задаёт [ADR 0053](0053-release-model.md); поправка меняет разделы 4 и 6.

- **Раздел 4.** Метка `type::hotfix` ведёт в release-ветку `release/X.Y` выпущенной линии, а не в
  `base_branch`. По умолчанию это последняя выпущенная линия; ветку при первом hotfix создают от
  последнего тега `vX.Y.Z` после подтверждения человека. `type::bug` по-прежнему ведёт в
  integration-ветку эпика. Стадия `changelog` пишет фрагмент changelog `changelog.d/<issue>.md` и не
  правит `CHANGELOG.md` и `harness/VERSION`. Target Version эпика не используется: версию вычисляет
  выпуск релиза.
- **Раздел 5.** Пару hotfix в release-ветке подтверждает выбор `ticket-impact`; полный прогон
  требуется на выпуске релиза из неё.
- **Раздел 6.** После выпуска релиза из release-ветки Sync-PR идёт из неё в `base_branch`, а после
  его merge — из `base_branch` в каждую открытую `integration/*`.

## Отклонённые варианты

- **Скил-оркестратор в сессии или флаг `--bug` в `/fast-implement`.** Ни один не даёт аудита в
  ledger и автономного выполнения, а флаг размывает правила `afk` и `pipeline::fast`.
- **Diagnostician внутри обычной цепочки batch.** Не даёт багу своего шага подтверждения причины и
  своего вида в консоли.
- **Architect с RCA в brief.** Архитектор повторяет готовый анализ, а красноту теста coordinator не
  проверяет.
- **Scoped QA подтверждает пару в `base_branch`.** Регрессия вне графа импортов (shell-hooks,
  шаблоны, Markdown-скиллы) попала бы в `master` в обход полного gate ADR 0023.
- **`[Unreleased]` или версия при создании integration-ветки.** `[Unreleased]` не даёт версии, а
  подъём `harness/VERSION` при создании ветки конфликтует, если две ветки получат одну версию.

## Операционные последствия

- Включение маршрута требует backend orchestration capability; без неё `/fix-bug` отказывает и
  предлагает `/fast-implement`.
- Старый runtime не открывает базу схемы `v9`; Python не создаёт batch bugfix, пока runtime не
  подтвердил `v9`.
- Изменение текста записи CHANGELOG после QA создаёт новый candidate и требует нового QA.
- Hotfix, выпущенный после другого hotfix, требует rebase issue-ветки и пересчёта patch-версии до
  стадии `changelog`.
- Консоль показывает тип batch, стадию, `red_test`, цель и выбор пары.
