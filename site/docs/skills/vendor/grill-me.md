# grill-me: проверка замысла вопросами

## 1. Название и локализация

- **Английское название:** `grill-me`
- **Русский перевод:** Проверка замысла вопросами.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/productivity/grill-me/SKILL.md)

## 2. Описание

Запускает интервью [`/grilling`](grilling.md) по плану или решению, чтобы найти скрытые допущения и
неясные границы. Сам скилл ничего не записывает: ни глоссария, ни решений. Если решения нужно сохранить в
репозитории, берите [`/grill-with-docs`](grill-with-docs.md).

## 3. Применение

Запускайте скилл командой `/grill-me`: сама модель его не выбирает. Порядок шагов, входные условия и
ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает закреплённую upstream-версию.

!!! note "В `engineering-suite` этот скилл заменён"

    В capability [`engineering-suite`](../../harness-guide.md) вместо него работает [first-party
    override](../grill-me.md). Он дополнительно собирает одобренный Discovery Context, то есть список файлов
    для будущей спецификации. `CONTEXT.md` и ADR он только читает. Неизменённую upstream-версию поставляет
    `mattpocock-suite`.

## Смотрите также {#see-also}

- [/grill-me](../grill-me.md): проектная версия интервью со сбором Discovery Context.
- [/grill-with-docs](../grill-with-docs.md): проектная версия интервью, которая ведёт глоссарий и ADR.
- [/to-spec](../to-spec.md): проектная версия, которая пишет спецификацию по одобренному Discovery Context.
- [Артефакты и черновики](../../agents/artifacts.md): где лежат черновики, тела PR и данные runtime.
- [Рабочий поток](../../guides/workflow.md): порядок скиллов от идеи до merge.
