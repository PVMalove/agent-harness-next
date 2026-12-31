# Карта навыков и ролей

Здесь собраны описания скиллов и ролей харнесса. Скиллы вы запускаете сами или их выбирает модель, а роли
назначает координатор `/implement`. На каждой странице есть русское название, триггеры, ответственность и
контракт входа и выхода (Input/Output). Все скиллы одной таблицей перечисляет
[краткий указатель](../reference/skills.md), а порядок их запуска показан на странице
[Рабочий поток](../guides/workflow.md). Схемы отдельных процессов (`/implement`, `/wayfinder`, `/triage` и
других) собраны в [галерее схем](../diagrams/index.md).

Источники лежат в `skills/first-party/engineering/`, `global-skills/`, `harness/orchestration/roles/`,
`harness/orchestration/playbook.md` и `harness/orchestration/pilot.md`.

## Идея и исследование

- [ask-matt](ask-matt.md): подсказывает, какой скилл или поток подходит к ситуации
- [wayfinder](wayfinder.md): ведёт карту решений для работы, которая не помещается в одну сессию
- [grilling](grilling.md): проводит интервью и проверяет план на прочность
- [grill-me](grill-me.md): то же интервью со сбором путей, важных для задачи
- [grill-with-docs](grill-with-docs.md): интервью, которое ведёт глоссарий и архитектурные решения
- [diagnosing-bugs](diagnosing-bugs.md): находит причину сложного бага и описывает остановку
- [triage](triage.md): проверяет входящие тикеты и готовит их к работе

## Спецификация и тикеты

- [to-spec](to-spec.md): записывает согласованное решение как спецификацию
- [publish-epic](publish-epic.md): публикует эпик и создаёт integration-ветку
- [to-tickets](to-tickets.md): делит спецификацию на тикеты с зависимостями
- [to-guide](to-guide.md): пишет руководство для тикета, код которого пишет человек

## Реализация

- [architect](architect.md#architect_1): сравнивает архитектурные варианты
- [implement](implement.md): ведёт тикет через роли и проверки
- [fast-implement](fast-implement.md): выполняет небольшой тикет в одной сессии
- [developer](developer.md#developer_1): вносит согласованное изменение и отчитывается о нём
- [tdd](tdd.md): ведёт цикл «красный — зелёный — рефакторинг»

## Качество и публикация

- [code-review](code-review.md): проверяет изменения по двум осям
- [qa-gate](qa-gate.md): запускает полный набор проверок проекта
- [delivery-stats](delivery-stats.md): считает, во что обошёлся эпик
- [to-pull-requests](to-pull-requests.md): открывает PR и завершает тикет после merge
- [release](release.md): выпускает версию по фрагментам changelog
- [fix-bug](fix-bug.md): исправляет баг или hotfix через отдельный batch

## Настройка

- [start-project](start-project.md): создаёт новый проект с харнессом
- [integrate-project](integrate-project.md): подключает харнесс к существующему проекту
- [setup-labels](setup-labels.md): создаёт метки в трекере

## Роли оркестрации

- [Coordinator](coordinator.md): ведёт batch и принимает отчёты
- [Architect](architect.md): готовит решение и план коммитов
- [Developer](developer.md): вносит изменение в issue-ветке
- [Database Migrations](database-migrations.md): заменяет developer в миграциях схемы и данных
- [Messaging Integration](messaging-integration.md): заменяет developer в работе с очередями и сообщениями
- [Verification](verification.md): повторяет проверку готового кандидата
- [Code Review](code-review-role.md): независимо проверяет кандидата
- [QA](qa.md): запускает проверки в чистом checkout
- [Conflict Resolver](conflict-resolver.md): разрешает конфликт с integration-веткой
- [Playbook](playbook.md): правила, по которым работает координатор
- [Pilot](pilot.md): автопилот эпика и измерения первых batch

<span id="upstream-skills"></span>

## Upstream { #upstream }

Описания всех 25 скиллов закреплённого набора `skills/vendor/mattpocock/` собраны в разделе
[Upstream](vendor/index.md). Их исходные `SKILL.md` вручную не правят. Если у скилла есть проектная версия
с тем же именем, страница этого раздела описывает её.

## Смотрите также {#see-also}

- [Краткий указатель скиллов](../reference/skills.md): все скиллы одной таблицей.
- [Полезные команды](../guides/commands.md): ежедневная проверка, запуск и очистка из терминала.
- [Рабочий поток](../guides/workflow.md): порядок скиллов и точки, где решение принимаете вы.
- [Агенты](../agents/index.md): субагенты проекта и общие инструкции.
- [Обнаружение skills](../runtime-discovery.md): каталоги, из которых агенты загружают скиллы.
- [Профили скиллов](../getting-started/settings/skill-profiles.md): как задать набор скиллов для проекта и для роли.
