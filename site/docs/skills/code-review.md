# /code-review — ревью по двум осям

`/code-review` проверяет diff от зафиксированной точки (коммит, ветка, тег или целевая ветка PR/MR)
по двум осям в параллельных субагентах [`code-review-standards`](../agents/code-review-standards.md) и
[`code-review-spec`](../agents/code-review-spec.md) и показывает отчёты рядом. Навык только сообщает находки и
код не меняет; прогон проверок проекта — задача [`/qa-gate`](qa-gate.md).

Если пользователь называет PR или MR, точкой отсчёта становится его целевая ветка: навык читает
целевую ветку и ветку-источник, выполняет `git fetch origin <target>` и сравнивает с
`origin/<target>`. Текущий checkout должен быть веткой-источником; иначе навык сообщает об этом
пользователю и ветку не переключает.

- **Standards:** соответствует ли код документированным стандартам репозитория. Сначала навык берёт
  активную [библиотеку стандартов](../guides/standards-library.md) с её чек-листами ревью (`C06`) и
  наблюдаемости (`C09`), а если её нет — документы репозитория вроде `CODING_STANDARDS.md` или
  `CONTRIBUTING.md`. Поверх них
  действует базовый список code smells Фаулера из `references/smell-baseline.md`. Стандарт
  репозитория важнее списка, а каждый smell — суждение, а не жёсткое нарушение.
- **Spec:** реализует ли код исходный тикет или спецификацию. Отчёт даёт статус по каждому критерию
  приёмки.

## Источники спецификации

Навык ищет тикет по ссылкам в коммитах или в названном PR/MR, по пути из аргумента или по файлу
спецификации под `docs/`, `specs/` или `.scratch/`. Если у тикета есть `## Parent: #<epic>`, навык
читает и эпик. Разделы спецификации `## Non-Goals & Rejected Alternatives` и
`## Surgical File & Contract Changes` вместе с разделами тикета `## Out of scope`,
`## Contract touchpoints` и `## Relevant Files (Discovery Context)` показывают, где изменение
вышло за рамки задачи. Без спецификации ось Spec пропускается, и это видно в отчёте.

## Результат

Отчёты осей выводятся под заголовками `## Standards` и `## Spec` без объединения и ранжирования, в
конце — по одной строке на ось. Язык отчёта задаёт `language` из [`.harness/project.json`](../getting-started/settings/project.md). Для
маршрута [`/implement`](implement.md) ([Context Package](../guides/orchestration/context.md) координатора, delta-review) правила лежат в
`references/gated-route.md`.

[Исходный SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/code-review/SKILL.md)

## Смотрите также {#see-also}

- [Руководство по code review](../guides/code-review.md): как запустить ревью и прочитать отчёт по двум осям.
- [/qa-gate](qa-gate.md): полный локальный прогон проверок перед PR.
- [Роль Code Review](code-review-role.md): обязательное ревью кандидата в конвейере.
- [Библиотека инженерных стандартов](../guides/standards-library.md): как подключить правила кода и переопределить их в проекте.
- [Review benchmark](../guides/review-benchmark.md): как измерить качество ревью на наборе примеров.
