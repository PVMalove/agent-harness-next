# Документация Agent Harness Next

Публичная документация — [pvmalove.github.io/agent-harness-next](https://pvmalove.github.io/agent-harness-next/).
Её исходники лежат в `site/`, локальный просмотр — `make docs-serve`, строгая сборка — `make docs-build`.

Корневой `docs/` — внутренняя документация для разработчика исходного репозитория. Она не
устанавливается в целевые проекты. Агентам доставляются только их собственные контракты:
руководства из `harness/project/instructions/`, runtime rules из `harness/project/rules/`, агенты из
`harness/project/agents/`, роли и playbook оркестрации, скиллы и hooks.

## Публичные страницы

| Страница | Содержимое |
| --- | --- |
| [Быстрый старт](../site/docs/getting-started/index.md) | Требования, установка, подключение к проекту и verification. |
| [Архитектура](../site/docs/architecture/index.md) | Слои, Rust runtime, store и безопасность. |
| [Справочник](../site/docs/reference/index.md) | CLI, конфигурация, hooks и агенты. |
| [Демо](../site/docs/demo/index.md) | Веб-консоль на демонстрационных данных. |

## Внутренние разделы

| Раздел | Содержимое |
| --- | --- |
| [ADR](./adr/) | Действующие архитектурные контракты по доменам. |
| [Руководства для агентов](../harness/project/instructions/) | Git, тикеты, артефакты, worktrees, блоки промпта агента доски задач (английские источники). Описания агентов — на [сайте](../site/docs/agents/index.md). |
| [Runtime rules](../harness/project/rules/) | Обязательные правила агентов, включая языковые. |
| [Skills](../site/docs/skills/index.md) | Русские описания first-party, global, role и vendor skills (на сайте). |
| [Hooks](../site/docs/hooks/index.md) | Описания проектных hooks и вспомогательных скриптов (на сайте). |
| [Backend-оркестрация](../site/docs/backend-orchestration.md) | Конфиг, coordinator, роли и lifecycle batch. |
| [Конфигурация консоли](../site/docs/console-configuration.md) | Целевой проект, мастер JSON, версии и откат. |
| [Technical English](../harness/project/rules/technical-english.md) | Правило английской координации агентов. |
| [Technical Russian](../harness/project/rules/technical-russian.md) | Правило технического русского языка и Keep a Changelog. |
| [Runtime discovery](../site/docs/runtime-discovery.md) | Обнаружение skills в Claude Code и Codex. |
| [Типовые запросы скиллов](./skills-trigger-queries.md) | Набор запросов, который проверяет срабатывание скиллов до и после правки описаний. |
| [Восстановление и runtime store](./adr/0030-runtime-store-ledger-reconciliation.md) | ADR 0030: записи восстановления в runtime store, сверка с authority lifecycle и граница гарантии. |
| [Каталог FMEA и remedy](./adr/0041-fmea-catalog-remedy.md) | ADR 0041: remedy-шаг только для проанализированных отказов, GUID записи, генерируемый `FmeaId` и производный SQLite. |
| [Остановка и RCA](./adr/0042-stop-triggers-rca.md) | ADR 0042: любой вызов человека из-за ошибки запускает RCA, агент продолжает со следующим тикетом. |
| [Жизненный цикл тикета в эпике](./adr/0043-ticket-lifecycle-status-done.md) | ADR 0043: `status::done`, закрытие при слиянии в `integration/*` и интеграционный PR. |
| [Две попытки по FMEA и RCA-тикет](./adr/0046-fmea-two-attempts-rca-ticket.md) | ADR 0046: две попытки восстановления по FMEA, ошибка без FMEA — сразу остановка, RCA-тикет заводится без подтверждения. |
| [Возврат в auto после восстановления](./adr/0047-auto-resume-after-human-recovery.md) | ADR 0047: `resume-stop`/`rewind --resume-auto` возвращает остановленный батч в `approval_policy: auto` до следующей остановки. |
| [Удаление закрытых batch](./adr/0048-closed-batch-purge.md) | ADR 0048: закрытый batch помечается состоянием `deleting` командой `batch mark-delete`, после чего purge удаляет его строки из runtime store; доказательства и цепочка аудита остаются. |
| [Постраничное чтение store](./adr/0049-runtime-store-paged-read.md) | ADR 0049: поле `page` запроса `state.read` (minor 10) читает коллекцию по страницам, поэтому `audit` длинной истории читается без отказа `answer_too_large`; старый runtime читает её целиком. |
| [ACP-транспорт адаптеров Gemini CLI](./adr/0050-gemini-acp-adapter.md) | ADR 0050: единый NDJSON-транспорт `gemini --acp` с `--policy` и `session/request_permission` (без `--yolo`), контейнерная аттестация ADR 0025 и внешний `gemini_test_author.py` (подтверждено на `@google/gemini-cli` `0.73.0`). |
| [Драйверы hooks для нескольких runtime](./adr/0051-runtime-hook-drivers.md) | ADR 0051 (заменён ADR 0059): декларативный слой `RuntimeHookDriver` и stdlib-модуль `hook_drivers.py` для `claude`, `codex` и `gemini`, матрица `GEMINI_SUPPORT` без `mark-qa-gate-passed` и доверие каталогу через `trustedFolders.json`. |
| [Маршрут bugfix](./adr/0052-bugfix-route.md) | ADR 0052: batch bugfix со своей машиной стадий, роль `diagnostician` с воспроизводящим тестом вместо architect, цель по метке `type::hotfix`/`type::bug`, patch-релиз hotfix, Target Version эпика, выбор `ticket-impact` и Sync-PR. |
| [Модель релизов](./adr/0053-release-model.md) | ADR 0053: фрагменты `changelog.d/<issue>.md` вместо правок `CHANGELOG.md` в PR тикета, версия при выпуске релиза из `harness/VERSION` ветки, release-ветки `release/X.Y` для hotfix и цепочка Sync-PR. |
| [Пользовательские flow и исполнение графа](./adr/0057-custom-flows-and-execution.md) | ADR 0057: `.harness/flows.json`, проверка графа, неизменяемый `flow_contract` и `flow_state` в runtime store, одноэтапное исполнение в worktree, совместимость со штатным pipeline и целевой контракт ролей/frontend-flow. |
| [Профили ресурсов и неизменяемые снимки](./adr/0058-worktree-resource-profiles-and-snapshots.md) | ADR 0058: каталог ресурсов и профили worktree, content-addressed снимки с лицензиями и provenance, транзакционное переключение с блокировкой и журналом, совместимость `install`/`update`/`health` и границы discovery. |
| [Ядро hooks и адаптер каждого ИИ](./adr/0059-hook-core-and-runtime-adapters.md) | ADR 0059: единый вход `guard.sh`, таблица правил `guard_rules.py`, адаптер на каждый ИИ, отказ при сбое и зависании, одна таблица действий вместо тестов каждого hook, переход установленного проекта. |

Порядок выпуска описан в [releases.md](../site/docs/agents/releases.md), рабочий процесс — в
[git-workflow.md](../harness/project/instructions/git-workflow.md). Дизайн публичного сайта и макеты — в
[rfc/docs-site.md](./rfc/docs-site.md),
[rfc/web-console-v3.md](./rfc/web-console-v3.md) (редизайн веб-консоли) и
[rfc/web-console-v4.md](./rfc/web-console-v4.md) (дизайн v4 «B3 + 5% Точки», 13 экранов).
