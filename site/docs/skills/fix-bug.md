# Fix bug: исправление бага

## 1. Название и локализация

- **Английское название:** `fix-bug`
- **Русский перевод:**

```text
Исправление бага
```

## 2. Полный перевод текста скила

<div class="ah-skill-text" markdown="1">

```yaml
name: fix-bug
description: "Исправляет тикет с меткой `type::bug` или `type::hotfix` через bugfix batch backend-оркестрации: выбирает цель по метке и `--target`, после подтверждения привязывает баг к эпику или создаёт `release/X.Y` и ведёт batch от диагностики через стадию changelog до publish. Вызывайте явно для тикета бага с меткой в проекте с backend-orchestration; не для фич и никогда для открытия PR или merge."
disable-model-invocation: true
```

### Исправление бага

Вызывайте только по явному запросу (`/fix-bug <ticket> [--target hotfix|hotfix=X.Y|integration=<branch>] [--qa full]`
или `$fix-bug` в Codex). Сначала прочитайте [`.harness/instructions/git-workflow.md`](../agents/git-workflow.md) §1–§2,
[`.harness/instructions/triage-labels.md`](../agents/triage-labels.md) и [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md); если какого-то
файла нет, попросите пользователя выполнить [`harness update`](../reference/cli.md) и остановитесь.

Ниже `coordinator.py` означает `python .harness/orchestration/coordinator.py --repo .`. Каждая запись
в трекер идёт через CLI трекера с файлом тела, одной командой публикации на вызов shell, как
определяет `.harness/instructions/issue-tracker.md`. В GitLab указывайте проект так, как определяет
его раздел GitLab → Conventions.

Никогда не открывайте PR, ничего не сливайте, не делайте push в `base_branch`, `integration/*` или
`release/*` и не создавайте и не переносите теги. Шаги 1 и 2 ничего не записывают: каждая остановка
на них происходит до любой записи в трекер, Git или ledger.

#### 1. Проверьте opt-in

Выполните `coordinator.py dispatch status`. Если команды нет или она отказывает, потому что проект
не выбрал [`backend-orchestration`](../backend-orchestration.md), остановитесь до любой записи. Назовите причину и предложите
[`/fast-implement`](fast-implement.md) или включение capability `backend-orchestration`, как описывает [`/implement`](implement.md) →
Route.

#### 2. Прочитайте тикет

Получите тикет через CLI трекера. На нём должна быть ровно одна из меток [`type::bug`](../reference/labels.md) и `type::hotfix`
и никакой другой метки `type::*`; иначе остановитесь до любой записи и назовите найденные метки и
две допустимые.

Запишите снимок тикета в `.harness/.sandboxes/scratch/fix-bug-<ID>.json`:

```json
{"ticket": "#<ID>", "labels": ["..."], "body": "...", "parent": null,
 "epics": [{"ticket": "#<E>", "body": "...", "labels": ["status::specs"], "state": "open"}]}
```

`parent` — это `{"ticket": "#<E>", "body": "..."}` родительского эпика, найденного по
`.harness/instructions/issue-tracker.md` → Child ticket, или `null`. `epics` перечисляет каждый
открытый тикет с `status::specs` с его телом, метками и состоянием.

#### 3. Выберите цель

Выполните `coordinator.py batch preflight --ticket '#<ID>' --kind bugfix --ticket-file <snapshot>`
с `--bugfix-target <value>`, если задан `--target`, и обычными оценками (`--definition-of-done`,
`--expected-file`, `--expected-changed-lines`). Остановку покажите человеку как есть: два эпика на
одну ветку, невыпущенная линия, баг без эпика и без `--target integration=<branch>` или цель,
противоречащая эпику бага. Никогда не выбирайте при неоднозначности.

Раздел ответа `bugfix_target` называет `target_ref`, смену метки `label`, эпик `epic`,
`release_branch` с её тегом `tag`, `confirmation_required` и упорядоченные `tracker_actions`.

#### 4. Подтвердите

Если `confirmation_required` не пуст, задайте человеку один явный вопрос, который называет цель,
смену метки (`target-override`), эпик, к которому присоединяется баг (`epic-attach`), и
release-ветку с её тегом (`release-branch-create`). Остановитесь до ответа. При отказе остановитесь:
batch не создаётся, и ничего не записывается.

#### 5. Примените подтверждённые действия

Только после согласия:

1. Если `release_branch.exists` равно false, выполните
   `coordinator.py batch release-branch --line X.Y --confirmed-by <human>`. Команда создаёт
   `release/X.Y` на remote от новейшего тега линии и никогда не сдвигает существующую ветку.
2. Примените `tracker_actions` по порядку через CLI трекера: `replace-label` меняет метку `type::*`;
   `link-parent` делает тикет дочерним для эпика по `.harness/instructions/issue-tracker.md` →
   Child ticket; `append-section` дописывает свой `text` в тело тикета через файл тела.
3. При любом сбое остановитесь без batch. Снова получите тикет, запишите новый снимок и повторите
   шаг 3: цель должна совпасть, а `tracker_actions` быть пустым, иначе остановитесь.

#### 6. Создайте bugfix batch

Поставьте `status::in-progress`, создайте [issue-worktree](../concepts/worktrees.md) так же, как `/implement`
(`.harness/skills/implement/references/issue-worktree.md`), затем выполните
`coordinator.py batch create --kind bugfix --target <target_ref>` с `--qa-scope full` только для
`--qa full`, `--required-gate review --required-gate qa`, значениями `--allowed-path` тикета и
`--allowed-path <fragments_dir>/<ID>.md`.

#### 7. Доведите batch до publish

Ведите batch так же, как `/implement` (`.harness/skills/implement/references/workers.md`,
`commit-plan.md`, `error-stops.md` и `recovery.md`), со следующими отличиями:

1. Отправьте `diagnostician`, затем выполните `coordinator.py batch red-test --batch <id>`.
2. Подтвердите причину: `coordinator.py batch auto-decide --batch <id> --ticket-rca-file <path>` или
   решение человека [`batch decide --decision accept`](../guides/orchestration/decisions.md). Hotfix всегда требует человека.
3. Отправьте developer, выполните `risk assess` и всегда отправляйте `code-review`.
4. На стадии `changelog` напишите запись по правилу «Changelog entries» из Technical Russian с
   окончанием `(#<ID>)` и выполните `coordinator.py batch changelog --batch <id> --entry-file <path>`.
   Команда коммитит фрагмент `patch`/`Fixed` поверх проверенного candidate; `CHANGELOG.md` и файлы
   версии не меняются. Остановка на правке changelog или версии возвращает работу developer решением
   человека.
5. Выполните `risk assess` для нового candidate, затем QA и publish.

#### 8. Завершите

Маршрут заканчивается принятым publish. Предложите [`/to-pull-requests <ID>`](to-pull-requests.md): он открывает PR в цель
batch после своего подтверждения. Никогда не открывайте PR здесь и никогда не делайте merge.

</div>

## 3. Контракты

- **Вход (Input/Brief):** тикет с меткой `type::bug` или `type::hotfix`, проект с opt-in
  `backend-orchestration`; необязательные `--target hotfix|hotfix=X.Y|integration=<branch>` и
  `--qa full`.
- **Выход (Output/Report):** [bugfix batch](../guides/fix-bug.md) с принятым publish, фрагмент changelog `patch`/`Fixed` в
  candidate до QA, при подтверждении — привязка бага к эпику или созданная ветка `release/X.Y`;
  PR открывает `/to-pull-requests`.

## Источник

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/fix-bug/SKILL.md)

## Смотрите также {#see-also}

- [Руководство «/fix-bug»](../guides/fix-bug.md): весь путь бага и hotfix по шагам.
- [/diagnosing-bugs](diagnosing-bugs.md): поиск причины бага и фаза RCA.
- [/release](release.md): сборка changelog, версия и PR выпуска.
- [/to-pull-requests](to-pull-requests.md): открытие PR и закрытие тикета после merge.
- [Чистый QA](../guides/orchestration/qa.md): как работает clean-room прогон, его область и очередь.
