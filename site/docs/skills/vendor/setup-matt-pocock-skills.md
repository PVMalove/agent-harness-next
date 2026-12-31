# setup-matt-pocock-skills: настройка инженерных скиллов

## 1. Название и локализация

- **Английское название:** `setup-matt-pocock-skills`
- **Русский перевод:** Настройка инженерных скиллов.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/setup-matt-pocock-skills/SKILL.md)

## 2. Описание

Один раз настраивает репозиторий для инженерных скиллов: трекер задач, словарь меток триажа и расположение
доменных документов. Upstream-версия записывает это в `docs/agents/` и добавляет раздел `## Agent skills`
в `CLAUDE.md` или `AGENTS.md`.

## 3. Применение

Запускайте скилл командой `/setup-matt-pocock-skills`: сама модель его не выбирает. Порядок шагов, входные
условия и ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает закреплённую
upstream-версию.

!!! note "В `engineering-suite` этот скилл заменён"

    В capability [`engineering-suite`](../../harness-guide.md) вместо него работает [first-party
    override](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/setup-matt-pocock-skills/SKILL.md).
    Он записывает трекер в поле `tracker` файла
    [`.harness/project.json`](../../getting-started/settings/project.md), а руководства ведёт в
    `.harness/instructions/`, куда их ставит `harness update`. Метки в трекере создаёт
    [`/setup-labels`](../setup-labels.md). Неизменённую upstream-версию поставляет `mattpocock-suite`.

## Смотрите также {#see-also}

- [Трекер задач](../../agents/issue-tracker.md): команды GitHub, GitLab и локального трекера.
- [Метки триажа](../../agents/triage-labels.md): значения меток и переходы между состояниями.
- [Настройки project.json](../../getting-started/settings/project.md): поля трекера, веток и проверок.
- [/setup-labels](../setup-labels.md): как создать метки проекта в трекере.
- [Указатель скиллов](../../reference/skills.md): что изменено в проектных версиях по сравнению с upstream.
