# ask-matt: выбор рабочего маршрута

## 1. Название и локализация

- **Английское название:** `ask-matt`
- **Русский перевод:** Выбор рабочего маршрута.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/ask-matt/SKILL.md)

## 2. Описание

Подсказывает, какой скилл или последовательность скиллов подходит к текущей ситуации. Это маршрутизатор по
скиллам: он только советует и не запускает выбранный скилл.

Главный поток upstream-версии ведёт от интервью к коду: [`/grill-with-docs`](grill-with-docs.md) →
[`/to-spec`](to-spec.md) → [`/to-tickets`](to-tickets.md) → [`/implement`](implement.md). Отдельные входы
в него: [`/triage`](triage.md) для входящих запросов, [`/diagnosing-bugs`](diagnosing-bugs.md) для сбоев и
[`/wayfinder`](wayfinder.md) для работы, которая не помещается в одну сессию.

## 3. Применение

Запускайте скилл командой `/ask-matt`: сама модель его не выбирает. Порядок шагов, входные условия и
ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает закреплённую upstream-версию.

!!! note "В `engineering-suite` этот скилл заменён"

    В capability [`engineering-suite`](../../harness-guide.md) вместо него работает [first-party
    override](../ask-matt.md). Он ведёт по маршруту проекта: добавляет `/publish-epic` между спецификацией и
    тикетами, выбор между `/implement` и `/fast-implement` по метке `pipeline::*` и `/to-pull-requests` в
    конце. Неизменённую upstream-версию поставляет `mattpocock-suite`.

## Смотрите также {#see-also}

- [/ask-matt](../ask-matt.md): проектная версия маршрутизатора с `/publish-epic` и `/fast-implement`.
- [Рабочий поток](../../guides/workflow.md): порядок скиллов от идеи до merge.
- [Примеры целиком](../../guides/examples.md): сквозные разборы работы от запроса до PR.
- [Карта скиллов и ролей](../index.md): проектные скиллы и роли оркестрации по этапам работы.
- [Upstream-скиллы](index.md): весь закреплённый набор и отметка, какие скиллы заменены.
