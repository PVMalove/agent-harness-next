# resolving-merge-conflicts: разрешение конфликтов Git

## 1. Название и локализация

- **Английское название:** `resolving-merge-conflicts`
- **Русский перевод:** Разрешение конфликтов Git.
- **Исходный скилл:** [`SKILL.md`](https://github.com/PVMalove/agent-harness-next/blob/master/skills/vendor/mattpocock/engineering/resolving-merge-conflicts/SKILL.md)

## 2. Описание

Разрешает конфликт незавершённого merge или rebase. Для каждого конфликта скилл выясняет, зачем сделано
каждое изменение: читает сообщения коммитов, PR и тикеты. Он сохраняет оба намерения, а если они
несовместимы, выбирает то, что отвечает цели слияния, и называет компромисс. Затем запускает проверки
проекта и доводит merge или rebase до конца. Операцию он не отменяет: флаг `--abort` под запретом.

## 3. Применение

Модель может выбрать скилл сама, а вы можете вызвать его командой `/resolving-merge-conflicts`. Порядок
шагов, входные условия и ограничения задаёт исходный `SKILL.md`. Эта страница только кратко описывает
закреплённую upstream-версию.

Проектной версии у этого скилла нет: capability [`engineering-suite`](../../harness-guide.md) ставит его
без изменений.

## Смотрите также {#see-also}

- [Роль Conflict Resolver](../conflict-resolver.md): как конфликт с integration-веткой разрешают внутри оркестрации.
- [Git workflow](../../agents/git-workflow.md): ветки, коммиты, шаблон тела PR и закрытие тикета.
- [Публикация и PR](../../guides/orchestration/publish.md): что оркестрация делает с принятым кандидатом.
- [/diagnosing-bugs](../diagnosing-bugs.md): проектная версия с поиском по памяти и фазой RCA.
- [block-direct-master](../../hooks/block-direct-master.md): какие коммиты и push в защищённые ветки блокируются.
