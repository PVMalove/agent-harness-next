# implement: реализация по задаче

## 1. Название и локализация

- **Английское название:** `implement`
- **Русский перевод:** Реализация по задаче.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/implement/SKILL.md)

## 2. Описание

Реализует работу по спецификации или тикетам в текущей сессии: где можно, через [`/tdd`](tdd.md) на
заранее согласованных швах. Проверку типов и отдельные тесты запускает по ходу работы, полный набор тестов
один раз в конце. Затем проверяет результат через [`/code-review`](code-review.md) и коммитит в текущую
ветку.

## 3. Применение

Запускайте скилл командой `/implement`: сама модель его не выбирает. Порядок шагов, входные условия и
ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает закреплённую upstream-версию.

!!! note "В `engineering-suite` этот скилл заменён"

    В capability [`engineering-suite`](../../harness-guide.md) вместо него работает [first-party
    override](../implement.md). Он работает иначе: проводит один тикет через отдельные роли architect,
    developer, code-review, qa и publish и сам код не пишет. Для него нужна capability
    [`backend-orchestration`](../../backend-orchestration.md). Ближе к upstream-версии короткий маршрут
    [`/fast-implement`](../fast-implement.md). Неизменённую upstream-версию поставляет `mattpocock-suite`.

## Смотрите также {#see-also}

- [/implement](../implement.md): проектная версия с ролями, гейтами и публикацией кандидата.
- [Руководство по /implement](../../guides/implement.md): как провести тикет через роли и гейты.
- [Роль Coordinator](../coordinator.md): кто ведёт batch и принимает отчёты ролей.
- [/to-tickets](../to-tickets.md): проектная версия с эпиком, оценкой и меткой маршрута.
- [/to-pull-requests](../to-pull-requests.md): проверка ветки, открытие PR и закрытие тикета.
