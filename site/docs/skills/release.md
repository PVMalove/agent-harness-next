# Release: выпуск релиза

## 1. Название и локализация

- **Английское название:** `release`
- **Русский перевод:**

```text
Выпуск релиза
```

## 2. Полный перевод текста скила

<div class="ah-skill-text" markdown="1">

```yaml
name: release
description: "Выпускает релиз `base_branch` или, с `--line X.Y`, ветки `release/X.Y` по фрагментам changelog: показывает версию, затем после отдельных подтверждений открывает тикет, ветку и PR выпуска и предлагает цепочку Sync-PR. Вызывайте явно, когда разработчик решил выпустить релиз; не для интеграционного PR эпика (используйте /to-pull-requests) и никогда для merge."
disable-model-invocation: true
```

### Выпуск релиза

Вызывайте только по явному запросу (`/release [--line X.Y]` или `$release` в Codex). Сначала прочитайте [`.harness/instructions/git-workflow.md`](../agents/git-workflow.md) §1–§2, [`.harness/instructions/triage-labels.md`](../agents/triage-labels.md) и [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md); если какого-то файла нет, попросите пользователя выполнить [`harness update`](../reference/cli.md) и остановитесь. Модель релизов такая: PR тикетов добавляют фрагменты changelog, а `CHANGELOG.md` и файлы версии меняет только выпуск релиза.

Ниже `release_cut.py` означает `python .harness/skills/release/scripts/release_cut.py`. При успехе скрипт печатает JSON, а при ошибке выпуска завершается с кодом 1 и одной строкой в stderr. В GitLab указывайте проект так, как определяет `.harness/instructions/issue-tracker.md` → GitLab → Conventions.

Никогда не сливайте PR, не делайте push в выпускаемую ветку, `base_branch`, `integration/*` или `release/*` и не создавайте и не переносите тег сами: тег на слитый коммит выпуска ставит workflow публикации.

#### 1. Определите выпускаемую ветку

- Без `--line` выпускаемая ветка — `base_branch` из [`.harness/project.json`](../getting-started/settings/project.md).
- С `--line X.Y` это `release/X.Y`. Выполните `git ls-remote --exit-code origin refs/heads/release/X.Y`; если ветки нет, остановитесь: release-ветку линии создаёт первый hotfix этой линии, а не этот скилл.
- [Worktree](../concepts/worktrees.md) должен быть чистым (`git status --porcelain` ничего не печатает). Получите выпускаемую ветку через fetch и запишите её SHA: `git rev-parse origin/<released-branch>`.
- Выполните `git switch --detach <записанный SHA>`, чтобы план читал файлы самой выпускаемой ветки.

#### 2. Покажите план

Выполните `release_cut.py plan --repo .`. Команда ничего не записывает. При ошибке остановитесь и покажите сообщение как есть: без фрагментов выпускать нечего; несколько файлов версии, найденных автоопределением, или файлы версии с расходящимися значениями перечисляются по имени. Никогда не выбирайте файл версии по приоритету и не угадывайте версию: разработчик задаёт `release.version_files` в `.harness/project.json` обычным тикетом.

Покажите разработчику выпускаемую ветку с записанным SHA, текущую версию, вычисленную версию `X.Y.Z`, файлы версии, файл changelog и каждый фрагмент с его тикетом, уровнем, категорией и текстом. Запросите первое подтверждение именно этого плана и остановитесь до ответа: этот шаг идёт до любой записи в трекер или Git. При отказе выполните `git switch -` и остановитесь.

#### 3. Создайте тикет и ветку выпуска

Только после первого подтверждения:

1. Запишите тело тикета в `docs/tasks/release-vX.Y.Z/release-vX.Y.Z.md`: выпускаемую ветку, версию и список фрагментов из плана. Создайте тикет с заголовком `Release vX.Y.Z` на языке проекта из `language` (для `ru`: `Выпуск vX.Y.Z`) и метками [`type::chore`](../reference/labels.md), `hitl` и `status::in-progress`:
    - GitHub: `gh issue create --title '<title>' --body-file <path>`, затем `gh issue edit <ID> --add-label 'type::chore,hitl,status::in-progress'`.
    - GitLab: `glab issue create -R <project-url> --title '<title>' --description-file <path> --yes`, затем `glab issue update <ID> -R <project-url> --label 'type::chore,hitl,status::in-progress'`.
    - Локальный трекер: файл тикета в `.scratch/release-vX.Y.Z/issues/` по `.harness/instructions/issue-tracker.md`.

    Переименуйте каталог в `docs/tasks/issue-<ID>-release-vX-Y-Z/`.
2. Снова выполните fetch. Если `origin/<released-branch>` сдвинулась с записанного SHA, план недействителен: вернитесь на прежнюю ветку и начните заново с шага 1.
3. Создайте issue-ветку от записанного SHA выпускаемой ветки: `git switch -c <branch>`, где `<branch>` соответствует `branch_pattern` (например, `feature/issue-<ID>-release-vX-Y-Z`).

#### 4. Соберите выпуск

1. Выполните `release_cut.py apply --repo . --version X.Y.Z`. Команда заново вычисляет версию и отклоняет другую: значит, фрагменты изменились после подтверждения, поэтому остановитесь и начните заново с шага 2 на новой ветке. При успехе она записала секцию `## [X.Y.Z] - <дата>` в changelog, удалила собранные фрагменты и записала `X.Y.Z` во все файлы версии. Если рядом с обновлённым `pyproject.toml` лежит `uv.lock`, `apply` обновляет в нём версию локального пакета и добавляет файл в `changed`: тогда `uv sync --locked` проходит без ручного `uv lock`.
2. Если в проекте есть проверка выпуска (в этом репозитории `python scripts/build_release.py --tag vX.Y.Z --check`), выполните её и остановитесь при ошибке.
3. Добавьте в индекс только пути, которые ответ `apply` перечисляет в `changed` и `removed` (`git add -- <path>...`), затем сделайте коммит отдельной командой `git commit -m 'chore: <краткое описание выпуска>'` по правилам коммитов из `.harness/instructions/git-workflow.md`.
4. Выполните полный [`/qa-gate`](qa-gate.md) на этом коммите и остановитесь при ошибке. Сделайте push: `git push -u origin <branch>`.

#### 5. Подтвердите и откройте PR выпуска

Подготовьте тело по `.harness/instructions/git-workflow.md` §3 в `.harness/.sandboxes/pr_body/pr-body-<ID>-release-vX-Y-Z.md`: версия, собранная секция, результат `/qa-gate` и финальный SHA. Футер — `Closes #<ID>`, если выпускаемая ветка является веткой по умолчанию, иначе `Related to #<ID>`.

Запросите у разработчика второе, отдельное подтверждение, что ветка становится PR выпуска; этот вопрос никогда не объединяется с первым. Назовите целевую ветку, версию и финальный SHA и остановитесь до ответа. После согласия откройте PR в выпускаемую ветку с метками `pr::ticket` и `type::chore`, одной командой публикации на вызов shell. Заголовок PR в точности совпадает с заголовком тикета из шага 3 (`Release vX.Y.Z`; для `ru`: `Выпуск vX.Y.Z`), без префикса, типа и другого текста: проверка changelog в CI узнаёт PR выпуска только по этому заголовку, а PR с любым другим заголовком считает PR тикета, которому запрещено менять changelog и файлы версии.

- GitHub: `gh pr create --base <released-branch> --head <branch> --title '<ticket-title>' --label pr::ticket --label type::chore --body-file <path>`.
- GitLab: `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests -X POST -f source_branch=<branch> -f target_branch=<released-branch> -f title='<ticket-title>' -f labels='pr::ticket,type::chore' -F description=@<path>`.

Удаляйте файл тела только после успешной команды.

#### 6. Требуйте полного прогона перед merge

PR выпуска без полного прогона на его финальном SHA сливать нельзя. Прежде чем просить разработчика о merge, требуйте на текущем head SHA PR, то есть финальном SHA, всего перечисленного:

- успешный прогон `/qa-gate` на этом SHA;
- зелёный полный CI на этом SHA, а не лёгкий прогон тестов diff;
- для проекта с opt-in [`backend-orchestration`](../backend-orchestration.md) — пару, подтверждённую выбором `full`; evidence с выбором `ticket-impact` или `ticket-diff` выпуск не подтверждает.

Если head SHA изменился, прежние доказательства недействительны: повторите прогон. Сообщите доказательства и попросите разработчика слить PR самому. Никогда не сливайте его. После того как разработчик подтвердит merge, проверьте его по состоянию PR (слит в выпускаемую ветку, head SHA равен финальному), затем отметьте тикет выполненным и закройте или проверьте его по `.harness/instructions/git-workflow.md` §2, шаг 7.

#### 7. Предложите цепочку Sync-PR

Дождитесь, пока workflow публикации опубликует релиз и появится тег `vX.Y.Z`: `git ls-remote --exit-code --tags origin refs/tags/vX.Y.Z`. Выпуск `base_branch` на этом заканчивается.

Выпуск `release/X.Y` возвращает изменения цепочкой Sync-PR и никогда напрямую в ветку `integration/*`:

1. Предложите Sync-PR из `release/X.Y` в `base_branch`.
2. Только после его merge предложите Sync-PR из `base_branch` в каждую открытую ветку `integration/*` (`git ls-remote --heads origin 'refs/heads/integration/*'`).

Каждый Sync-PR открывается только после своего отдельного подтверждения. Он несёт метку `pr::sync`, не несёт метки `type::*`, а его тело не содержит закрывающих ключевых слов (`Closes`, `Fixes`, `Resolves`): он не закрывает тикетов. Назовите его `Sync <source> into <target>` и запишите тело в `.harness/.sandboxes/pr_body/pr-body-<ID>-sync-<target-slug>.md`. Откройте его с исходной веткой в качестве head:

- GitHub: `gh pr create --base <target> --head <source> --title '<title>' --label pr::sync --body-file <path>`.
- GitLab: `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests -X POST -f source_branch=<source> -f target_branch=<target> -f title='<title>' -f labels=pr::sync -F description=@<path>`.

Конфликт разбирает существующий маршрут разрешения конфликтов, а не push в целевую ветку. Никогда не сливайте Sync-PR.

</div>

## 3. Контракты

- **Вход (Input/Brief):** `.harness/project.json` с `base_branch`, `branch_pattern` и необязательным объектом `release`; фрагменты changelog в `changelog.d/`; `--line X.Y` для линии релиза.
- **Выход (Output/Report):** тикет выпуска, его issue-ветка с собранной секцией `CHANGELOG.md` и поднятыми файлами версии, PR выпуска после второго подтверждения, затем предложенные Sync-PR.

## Источник

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/release/SKILL.md)

## Смотрите также {#see-also}

- [Выпуск версии](../guides/release.md): как провести выпуск по шагам и что проверить.
- [Правила выпуска](../agents/releases.md): линии версий, теги и порядок синхронизации.
- [/fix-bug](fix-bug.md): исправление бага или hotfix через bugfix batch.
- [/qa-gate](qa-gate.md): полный локальный прогон проверок перед PR.
- [/to-pull-requests](to-pull-requests.md): открытие PR и закрытие тикета после merge.
