# Upstream-скиллы

Здесь описаны 25 скиллов из репозитория [`mattpocock/skills`](https://github.com/mattpocock/skills). Harness
поставляет их байт в байт: снапшот закреплён за одним коммитом и не правится вручную. Версию, коммит и дату
снапшота хранит [`UPSTREAM.lock`](https://github.com/PVMalove/agent-harness-next/blob/master/third_party/mattpocock-skills/UPSTREAM.lock).

Какие из них попадут в проект, зависит от выбранных [capabilities](../../harness-guide.md):

- `mattpocock-suite` ставит весь набор без изменений;
- `project-foundation` ставит без изменений пять скиллов: `domain-modeling`, `grilling`, `handoff`, `research` и
  `writing-for-agents`;
- `engineering-suite` заменяет 13 скиллов проектными версиями, а остальные 12 ставит без изменений.

Проектная версия (first-party override) носит то же имя и вызывается той же командой, но следует процессу
harness: меткам, integration-веткам и гейтам. Поэтому в проекте с `engineering-suite` читайте страницу из
последней колонки, а страница в первой колонке описывает исходную версию.

| Скилл | Описание | В `engineering-suite` |
| --- | --- | --- |
| [ask-matt](./ask-matt.md) | Выбор рабочего маршрута | заменён: [`/ask-matt`](../ask-matt.md) |
| [code-review](./code-review.md) | Проверка изменений | заменён: [`/code-review`](../code-review.md) |
| [codebase-design](./codebase-design.md) | Проектирование модулей | без изменений |
| [diagnosing-bugs](./diagnosing-bugs.md) | Диагностика ошибок | заменён: [`/diagnosing-bugs`](../diagnosing-bugs.md) |
| [domain-modeling](./domain-modeling.md) | Моделирование предметной области | без изменений |
| [grill-me](./grill-me.md) | Проверка замысла вопросами | заменён: [`/grill-me`](../grill-me.md) |
| [grill-with-docs](./grill-with-docs.md) | Интервью с фиксацией решений | заменён: [`/grill-with-docs`](../grill-with-docs.md) |
| [grilling](./grilling.md) | Стресс-тест идеи | заменён: [`/grilling`](../grilling.md) |
| [handoff](./handoff.md) | Передача контекста | без изменений |
| [implement](./implement.md) | Реализация по задаче | заменён: [`/implement`](../implement.md) |
| [improve-codebase-architecture](./improve-codebase-architecture.md) | Углубление архитектуры | без изменений |
| [prototype](./prototype.md) | Проверочный прототип | без изменений |
| [research](./research.md) | Исследование источников | без изменений |
| [resolving-merge-conflicts](./resolving-merge-conflicts.md) | Разрешение конфликтов Git | без изменений |
| [setup-matt-pocock-skills](./setup-matt-pocock-skills.md) | Настройка инженерных скиллов | заменён: [исходный `SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/setup-matt-pocock-skills/SKILL.md) |
| [tdd](./tdd.md) | Разработка через тесты | заменён: [`/tdd`](../tdd.md) |
| [teach](./teach.md) | Обучение в рабочем окружении | без изменений |
| [to-questionnaire](./to-questionnaire.md) | Передача вопроса эксперту | без изменений |
| [to-spec](./to-spec.md) | Публикация спецификации | заменён: [`/to-spec`](../to-spec.md) |
| [to-tickets](./to-tickets.md) | Декомпозиция на тикеты | заменён: [`/to-tickets`](../to-tickets.md) |
| [triage](./triage.md) | Разбор входящих задач | заменён: [`/triage`](../triage.md) |
| [wait-what](./wait-what.md) | Повторное объяснение | без изменений |
| [wayfinder](./wayfinder.md) | Карта крупной работы | заменён: [`/wayfinder`](../wayfinder.md) |
| [wizard](./wizard.md) | Интерактивный мастер действий | без изменений |
| [writing-for-agents](./writing-for-agents.md) | Документы для агентов | без изменений |

## Смотрите также {#see-also}

- [Карта скиллов и ролей](../index.md): проектные скиллы и роли оркестрации по этапам работы.
- [Указатель скиллов](../../reference/skills.md): что изменено в проектных версиях по сравнению с upstream.
- [Обнаружение skills](../../runtime-discovery.md): каталоги, из которых агенты загружают скиллы.
- [Профили скиллов](../../getting-started/settings/skill-profiles.md): как задать набор скиллов для проекта и для роли.
- [Обновление](../../guides/update.md): как получить новую версию harness в проекте.
