# Метки

Метки разбиты на оси, и у каждой оси свои метки. Состояние в пайплайне и исполнитель работы лежат на
разных осях: тикет может нести `status::ready` и `hitl` одновременно, это два разных утверждения.

## Оси

| Ось | Значения | Кто применяет |
| --- | --- | --- |
| Тип | `type::bug`, `type::feature`, `type::refactoring`, `type::chore`, `type::security`, `type::performance`, `type::hotfix` | [`/triage`](../skills/triage.md) |
| Режим исполнения | `hitl`, `afk` | `/triage`, [`/to-tickets`](../skills/to-tickets.md) |
| Состояние | `status::specs`, `status::ready`, `status::in-progress`, `status::blocked`, `status::done` | `/triage`, [`/publish-epic`](../skills/publish-epic.md), `/to-tickets`, [`/implement`](../guides/implement.md), [`/fast-implement`](../guides/fast-implement.md), [`/to-pull-requests`](../skills/to-pull-requests.md) |
| Маршрут | `pipeline::fast`, `pipeline::full` | `/to-tickets`, `/triage` |
| Контекст | `task-report::required`, `resolution::wontfix`, `rca::done` | `/publish-epic`, `/to-tickets`, `/triage`, фаза RCA [`/diagnosing-bugs`](../skills/diagnosing-bugs.md) |
| Вид PR | `pr::ticket`, `pr::integration`, `pr::sync` | `/to-pull-requests`, [`/release`](../guides/release.md) |
| Wayfinder | `wayfinder:map`, `wayfinder:research`, `wayfinder:prototype`, `wayfinder:grilling`, `wayfinder:task` | [`/wayfinder`](../skills/wayfinder.md) |

`hitl` означает, что работу выполняет человек по руководству. `afk` означает, что задачу можно
отдать агенту. Тикет, который меняет только документацию (`docs/`, `site/`, `README.md`, `CHANGELOG.md`),
получает `hitl`: человек читает текст и решает, готов ли он к публикации.

Маршрут есть только у `afk`-тикетов: мелкая задача идёт коротким путём, крупная проходит полный цикл с гейтами.
`/to-tickets` выводит метку из оценки в story points по порогам
[`story_points`](../getting-started/settings/project.md), и вы можете её сменить до публикации. `/triage` story
points не считает: он предлагает `pipeline::fast` или `pipeline::full` с обоснованием и ставит метку, с которой
вы согласились.

Ось `pr::*` ставится на PR, а не на тикет, и у каждого PR ровно одна такая метка. `pr::ticket`
получает PR одного тикета, в том числе PR тикета без эпика в `base_branch`; он наследует `type::*`
тикета. `pr::integration` получает любой PR, у которого head — ветка `integration/*`, в какую бы
ветку он ни шёл; `type::*` у него нет, потому что он собирает тикеты разных типов. `pr::sync` получает PR,
который переносит уже выпущенные изменения дальше: из `release/X.Y` в `base_branch`, а затем из `base_branch` в
каждую открытую `integration/*`. У него нет `type::*`, и тикетов он не закрывает.

`rca::done` означает, что баг-тикет создан из завершённого RCA: метка ставится рядом с `type::bug` и не
заменяет её. `type::hotfix` означает срочное исправление выпущенной версии: оно идёт в `release/X.Y` последней
выпущенной линии, если другую линию не выбрали явно. Оба типа багов ведёт [`/fix-bug`](../guides/fix-bug.md).

Необязательные информационные оси `priority::*`, `severity::*` и `env::*` (последняя нужна проектам, которые
различают окружения развёртывания) описаны в инструкции
[«Метки триажа»](../agents/triage-labels.md). В проекте она лежит в `.harness/instructions/triage-labels.md`.

## Правило одной метки

На оси состояния у тикета ровно одна метка. Переход `status::ready` → `status::in-progress`
заменяет метку, вторую метку он не добавляет; так же меняется `status::blocked`. Две метки состояния
считаются ошибкой: с ними неясно, какой маршрут выбрать и можно ли автоматически взять тикет.

Пока стоит `status::specs`, метку режима не ставят: на этапе проработки ещё не решено, кто будет
исполнять. `hitl`-тикетам метку маршрута `pipeline::*` не ставят, короткий путь к ним не применяется.

## State machine

1. **Нет метки состояния.** Issue по умолчанию ждёт триажа.
2. **`status::specs`.** Эпик или крупная задача: по ней пишут спецификацию и нарезают тикеты. В работу
   такой тикет не берут.
3. **`status::ready`.** Тикет полностью описан, его можно брать в работу.
4. **`status::in-progress`.** По тикету идёт активная сессия. `/implement` и `/fast-implement` ставят
   метку до создания ветки и первой правки.
5. **`status::blocked`.** Тикет ждёт зависимость или ответ человека. Блокировку ставят за зависимость
   по результату, пересечение файлов к ней не относится.
6. **Обратно в `status::ready`.** Блокер снят, когда предшественник закрыт, а закрывают его только
   после подтверждённого мержа. Открытый PR, принятый QA и push блокер не снимают.

После подтверждённого мержа `/to-pull-requests` заменяет `status::in-progress` на `status::done` и закрывает
тикет; тикет, который трекер закрыл сам по `Closes #<ID>`, получает метку сразу после проверки закрытия.

Состояние можно сменить и на доске задач [веб-консоли](../demo/index.md): карточку переносят из бэклога в
готовые, если все блокеры закрыты, и обратно, из готовых в работу, а из работы в готовые, если нет активного
batch. Перенос в бэклог ставит `status::blocked`. Остальные переносы консоль отклоняет, потому что эти колонки
следуют за batch, PR и закрытием тикета.

Если тикет отклонён, с него снимают `status::*`, ставят `resolution::wontfix` и закрывают его.

## Где что применяется

| Шаг | Что применяет |
| --- | --- |
| `/triage` | Тип, режим исполнения, для `afk` маршрут `pipeline::*`, состояние; отклонение закрывает тикет с `resolution::wontfix` |
| `/publish-epic` | `type::*`, `status::specs` и `task-report::required` на эпик |
| `/to-tickets` | Режим, маршрут `pipeline::*`, `status::ready` или `status::blocked` |
| `/implement`, `/fast-implement` | `status::in-progress` вместо текущей метки состояния |
| `/to-pull-requests` | PR тикета: `pr::ticket` и `type::*` тикета; интеграционный PR: `pr::integration` без `type::*`. После merge: `status::done` вместо `status::in-progress`; `status::blocked` → `status::ready` у разблокированных зависимых. С `--release <epic>` после merge интеграционного PR в `base_branch`: `status::done` вместо `status::specs` у эпика |
| Фаза RCA `/diagnosing-bugs` | После явного «да» разработчика: `type::bug` и `rca::done` на новый баг-тикет; `status::blocked` у остановленного тикета, если баг его блокирует |

## Смотрите также {#see-also}

- [Рабочий поток](../guides/workflow.md): какие команды проводят тикет от идеи до merge.
- [Setup Labels](../skills/setup-labels.md): как создать метки в трекере нового проекта.
- [Трекер задач](../agents/issue-tracker.md): команды `gh` и `glab`, которыми агент меняет метки.
- [Git workflow](../agents/git-workflow.md): как метки связаны с ветками, PR и закрытием тикета.
- [Глоссарий](glossary.md): определения epic, frontier, batch и других терминов.
