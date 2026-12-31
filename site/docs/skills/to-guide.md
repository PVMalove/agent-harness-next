# /to-guide — руководство для ручной реализации

Запускайте `/to-guide` вручную (в Codex используйте `$to-guide`) для `hitl`-тикета, который человек
реализует сам. Навык готовит пошаговое руководство с готовыми промптами для AI IDE (Cursor, Copilot
Chat). Код, ревью, `qa-gate` и PR остаются за человеком, а руководство называет команды для них:
PR и закрытие тикета идут через `/to-pull-requests`.

## Подготовка

1. Навык читает тикет и проверяет блокеры. Если тикет в [`status::specs`](../reference/labels.md) или без `hitl`, он
   спрашивает, продолжать ли.
2. Границы берутся из разделов тикета `## Relevant Files (Discovery Context)` и
   `## Contract touchpoints` и сверяются с кодом. Раздел `## Out of scope` в руководство не попадает.
   Файл вне границ навык отмечает как требующий одобрения мейнтейнера.
3. Навык назначает тикет на мейнтейнера и меняет метку на `status::in-progress` командами из
   [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md) (Wayfinding operations → Claim и Replace the status label).

## Руководство

Руководство строится по шаблону `references/guide-template.md` из пяти разделов:

1. контекст и ограничения;
2. карта файлов;
3. шаги с промптами;
4. проверка;
5. действия после реализации: [`/code-review`](code-review.md), коммит и push, затем `/to-pull-requests <ID>` для
   PR/MR и, после слияния, для закрытия тикета. Навык подставляет реальные `<ID>` и
   `<target-branch>` и не копирует команды трекера.

PR/MR, открытый через `/to-pull-requests <ID>`, получает метки `pr::ticket` и `type::*` тикета;
что навык делает после слияния, описано на странице [`/to-pull-requests`](to-pull-requests.md).

Каждый промпт самодостаточен, начинается с теста и ссылается на критерий приёмки и его команду
`Verify`. Проверка берётся из критериев `Action -> Verify` тикета или раздела
`## Acceptance & Verification Criteria` спецификации. Руководство пишется на языке из
[`.harness/project.json`](../getting-started/settings/project.md) и сохраняется в `docs/tasks/`, для дочерней задачи — в каталог эпика.

[Исходный SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/to-guide/SKILL.md)

## Смотрите также {#see-also}

- [/to-tickets](to-tickets.md): разбиение спецификации на тикеты.
- [/developer и роль developer](developer.md): как вносится изменение и что входит в отчёт.
- [/to-pull-requests](to-pull-requests.md): открытие PR и закрытие тикета после merge.
- [Артефакты](../agents/artifacts.md): где лежат черновики спецификаций и тикетов.
