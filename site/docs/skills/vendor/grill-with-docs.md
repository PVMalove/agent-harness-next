# grill-with-docs: интервью с фиксацией решений

## 1. Название и локализация

- **Английское название:** `grill-with-docs`
- **Русский перевод:** Интервью с фиксацией решений.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/grill-with-docs/SKILL.md)

## 2. Описание

Проводит интервью [`/grilling`](grilling.md) вместе с [`/domain-modeling`](domain-modeling.md): по ходу
разговора записывает термины в глоссарий `CONTEXT.md`, а решения в ADR.

## 3. Применение

Запускайте скилл командой `/grill-with-docs`: сама модель его не выбирает. Порядок шагов, входные условия
и ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает закреплённую
upstream-версию.

!!! note "В `engineering-suite` этот скилл заменён"

    В capability [`engineering-suite`](../../harness-guide.md) вместо него работает [first-party
    override](../grill-with-docs.md). Он меняет глоссарий и создаёт ADR только после вашего явного согласия на
    каждую запись. Неизменённую upstream-версию поставляет `mattpocock-suite`.

## Смотрите также {#see-also}

- [/grill-with-docs](../grill-with-docs.md): проектная версия интервью, которая ведёт глоссарий и ADR.
- [/grill-me](../grill-me.md): проектная версия интервью со сбором Discovery Context.
- [/to-spec](../to-spec.md): проектная версия, которая пишет спецификацию по одобренному Discovery Context.
- [/publish-epic](../publish-epic.md): как опубликовать спецификацию эпиком и создать integration-ветку.
- [Глоссарий](../../reference/glossary.md): термины harness.
