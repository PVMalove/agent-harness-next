# triage: разбор входящих задач

## 1. Название и локализация

- **Английское название:** `triage`
- **Русский перевод:** Разбор входящих задач.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/triage/SKILL.md)

## 2. Описание

Ведёт issue и внешние PR по состояниям триажа: классифицирует, проверяет заявленное, при неясности
проводит интервью и пишет задание, готовое для агента. Upstream-версия использует две категории (`bug`,
`enhancement`) и пять состояний: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`,
`wontfix`.

## 3. Применение

Запускайте скилл командой `/triage`: сама модель его не выбирает. Порядок шагов, входные условия и
ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает закреплённую upstream-версию.

!!! note "В `engineering-suite` этот скилл заменён"

    В capability [`engineering-suite`](../../harness-guide.md) вместо него работает [first-party
    override](../triage.md). Он работает с [метками проекта](../../agents/triage-labels.md) `type::*`,
    `status::*`, `hitl`/`afk` и предлагает маршрут `pipeline::*`. Неизменённую upstream-версию поставляет
    `mattpocock-suite`.

## Смотрите также {#see-also}

- [/triage](../triage.md): проектная версия с метками `type::*` и `status::*`.
- [Метки](../../reference/labels.md): краткая таблица меток тикетов и PR.
- [/setup-labels](../setup-labels.md): как создать метки проекта в трекере.
- [/fix-bug](../../guides/fix-bug.md): как исправить баг или подготовить hotfix.
- [Примеры целиком](../../guides/examples.md): сквозные разборы работы от запроса до PR.
