# Git workflow: feature-ветка и PR

Руководство описывает только правила Git, задач и PR. Opt-in [backend-оркестрация](../backend-orchestration.md), которую ведёт [`/implement`](../skills/implement.md), следует `.harness/orchestration/playbook.md`.

### 1. Базовые ограничения и инструменты { #1-fundamental-constraints-tooling }

Правила этого раздела поставляются как runtime rule `.claude/rules/git-delivery.md` (источник `harness/project/rules/git-delivery.md`). Claude Code загружает его автоматически. Codex каталог `.claude/rules/` не загружает: раздел Runtime в `AGENTS.md` требует прочитать файл в начале каждой сессии. Для Codex это явное чтение по указателю, а не автоматическая загрузка. В установленном `.harness/instructions/git-workflow.md` раздел 1 — указатель на это правило со списком имён правил.

* **Zero Direct Commits (никаких прямых коммитов).** `base_branch`, каждая ветка `integration/*` и каждая ветка `release/*` защищены. Агенты коммитят и пушат только из изолированной ветки задачи, подходящей под `branch_pattern`. Разрешён push, который только создаёт отсутствующую на remote ветку `release/X.Y`: первый hotfix выпущенной линии создаёт её от последнего тега `vX.Y.Z` этой линии после подтверждения разработчика. Для [`/publish-epic`](../skills/publish-epic.md) действуют два исключения для новой ветки `integration/*`, которой нет в удалённом репозитории. Первое исключение разрешает `/publish-epic` закоммитить в неё grill-документы: `CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`, `docs/adr/**` и `**/docs/adr/**`. Коммит должен быть отдельным `git commit` только с опциями сообщения, а в индексе должны лежать только grill-документы. Второе исключение разрешает `/publish-epic` отправить эту ветку, чтобы создать её. Для коммита hook проверяет `origin`, для push проверяет remote из команды. Если ветка там уже есть или remote проверить не удаётся, hook блокирует команду.
* **Только CLI.** Для операций с репозиторием и задачами используйте исключительно `git` и CLI трекера: GitHub CLI (`gh`) или GitLab CLI (`glab`). На GitLab называйте проект явно в каждой команде: каждая команда `glab` принимает `-R <project-url>`, а каждый вызов `glab api` пишется как `GITLAB_HOST=<host> glab api projects/<project-id>/...`. `<host>`, `<project-url>` и `<project-id>` определены в [issue-tracker.md](issue-tracker.md) → GitLab → Conventions.
* **Тело из файла, а не в команде.** Каждое тело или комментарий, публикуемые через `gh`/`glab`, ОБЯЗАНЫ браться из файла по читаемому буквальному пути. Нельзя использовать inline `--body "..."`, `--description "..."` или `--message "..."`, shell heredoc, shell-переменную и `-` (stdin). Вложенные кавычки, обратные апострофы и правила экранирования PowerShell непредсказуемо ломают inline-текст, а hook публичных метаданных ([`block-public-attribution`](../hooks/block-public-attribution.md)) проверяет содержимое файла и отклоняет shell-переменную, stdin и отсутствующий путь. Оба трекера следуют одному контракту публикации:
  * **GitHub:** тела задач, PR и комментариев передаются через `--body-file <path>` (`gh issue create`/`edit`, `gh pr create`/`edit`, `gh issue comment`, `gh pr comment`).
  * **GitLab:** тела MR и задач передаются через `--description-file <path>` (`glab mr create`/`update`, `glab issue create`/`update`); MR, который открывает `glab api projects/<project-id>/merge_requests -X POST`, принимает описание как `-F description=@<path>`. Комментарии к задачам и MR идут через notes API: `GITLAB_HOST=<host> glab api projects/<project-id>/issues/<iid>/notes -F body=@<path>` и `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests/<iid>/notes -F body=@<path>`, потому что `glab issue note` и `glab mr note` принимают только inline `--message` и не читают файл.

  Для задачи или спецификации путь ведёт к уже написанному файлу черновика (см. [issue-tracker.md](issue-tracker.md)). Для тела PR/MR или комментария (включая отчёт о завершении `task-report::required`, опубликованный комментарием к задаче) используйте только репозиторные черновики: `.harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md` для тела PR/MR или `.harness/.sandboxes/pr_body/issue-comment-<issue>-<slug>.md` / `pr-comment-<issue>-<slug>.md` для комментария. Hook [`block-scratch-outside-docs-tasks`](../hooks/block-scratch-outside-docs-tasks.md) проверяет basename и разрешает только имя с `pr-body`, `pr-comment` или `issue-comment`; любое другое имя в том же каталоге он отклоняет. Выполняйте одну команду публикации за вызов shell. Никогда не используйте `docs/tasks/`; удаляйте файл только после успешной команды, а при ошибке оставляйте его для повторной попытки.
* **Метаданные только о проекте.** Сообщения коммитов, заголовки и тела PR/MR, текст задач и комментарии описывают изменение проекта. Имена runtime, ассистентов и моделей (Claude, Codex, OpenAI, ChatGPT, GPT, Copilot, Gemini) и пути проекта разрешены. Формируя коммит, агент никогда не добавляет себя в авторы или соавторы. Трейлеры `Co-Authored-By` разработчиков-людей разрешены. Не добавляйте автоматическую атрибуцию: утверждение «generated/written by <assistant>», пометку AI-generated или URL сессии ассистента. Локальный hook (`block-public-attribution`) отклоняет известные подписи ассистентов и эти формы атрибуции, но личность автора не устанавливает. Harness не устанавливает CI-проверку в целевой проект, поэтому проект, которому нужна серверная проверка, добавляет её сам.
* **Сначала задача.** Разработка не начинается без зарегистрированной задачи. Все задачи реализации ОБЯЗАНЫ быть созданы заранее через `gh issue create` (на GitLab через `glab issue create -R <project-url>`). Для локального markdown-трекера это условие выполняет создание файла задачи в `.scratch/<feature-slug>/issues/` (см. [issue-tracker.md](issue-tracker.md)). `/implement` запускает pipeline architect → developer → code-review → qa → publish с гейтами и заканчивается после публикации принятого candidate, а затем предлагает отдельную ручную команду `/to-pull-requests <ticket>` для завершения PR и задачи; [`/fast-implement`](../skills/fast-implement.md) заканчивается так же после собственных commit и push.
* **Zero Auto-Merge (никакого автоматического merge).** Агент никогда не делает merge pull request сам (`gh pr merge`/`glab mr merge` или аналог). Merge в `integration/*` или `base_branch` делает только разработчик, вручную, после его подтверждения на шаге «Human QA и Merge» ниже. Правило безусловно и не зависит от режима выполнения задачи `hitl`/`afk` (см. [triage-labels.md](triage-labels.md)): `afk` означает, что агент может реализовать работу без присмотра, но не что он может выпустить её без присмотра.
* **Подтверждение перед PR.** Агент не запускает `gh pr create`/`glab mr create` и не отправляет POST-запрос `glab api` к `merge_requests`, который открывает MR, не получив явного согласия разработчика, что ветка готова стать PR. Эта точка проверки отдельная и более ранняя, чем «Human QA и Merge» ниже (он покрывает ревью *после* создания PR): завершённые реализация, тесты и code-review сами по себе согласия на открытие PR не означают. Как и Zero Auto-Merge, этот гейт не ослабляется для задач с меткой `afk`.

### 2. Последовательность работы { #2-workflow-sequence }

Эпик использует одну ветку `integration/<service-or-team>`. [`/to-spec`](../skills/to-spec.md) сохраняет спецификацию локально. `/publish-epic` публикует эпик, указывает ветку в разделе `## Integration Branch` и создаёт её от `origin/<base_branch>`, если её нет. [`/to-tickets`](../skills/to-tickets.md) копирует точное значение в каждую дочернюю задачу. Integration-ветка служит целью PR для дочерней работы, а отдельный интеграционный PR переносит integration-ветку в `base_branch` или в другую ветку `integration/*` (шаг 8).

[Модель релизов](../guides/release.md) добавляет ещё три части. PR тикетов добавляют фрагменты changelog, а `CHANGELOG.md` и файлы версии меняет только выпуск релиза (шаг 9). Выпущенная линия `X.Y` по требованию получает защищённую ветку `release/X.Y`, и hotfix идут в неё (шаг 1). Выпущенные изменения возвращаются через Sync-PR (шаг 10).

1. **Инициализация (ветвление).**
   Для каждой задачи создаётся изолированная ветка от точной integration-ветки эпика, а не от той ветки, которая случайно уже выбрана. Если у задачи нет эпика, используйте `base_branch`.
   * **Hotfix:** ветка тикета `type::hotfix` создаётся от `release/X.Y` последней выпущенной линии (наибольший тег `vX.Y.Z`), и PR нацелен на неё; явный выбор линии допускает и более старую. Если `release/X.Y` нет, её создают от последнего тега `vX.Y.Z` линии только после подтверждения разработчика: `git branch release/X.Y vX.Y.Z` и push, который только создаёт ветку. Фикс, уже влитый в `base_branch` после тега линии, попадает в `release/X.Y` отдельным hotfix-тикетом с cherry-pick коммита.
   * **Баг без эпика:** тикет `type::bug` нацелен на ветку `integration/*`. Если у него нет эпика, после подтверждения разработчика он становится дочерним тикетом эпика своей целевой integration-ветки: эпик становится его родителем, а тикет получает раздел `## Integration Branch` эпика. Интеграционный PR учитывает его как обычный дочерний тикет.
   * **Формат:** должен соответствовать `branch_pattern` из [`.harness/project.json`](../getting-started/settings/project.md) (по умолчанию `feature/issue-<ID>-<short-slug>`, где `<ID>` означает номер задачи в трекере, а `<short-slug>` означает короткое транслитерированное описание задачи со словами через дефис или подчёркивание).
   * **Команда:** `git fetch origin <integration-branch> && git switch -c feature/issue-<ID>-<slug> --track origin/<integration-branch>`. Для задачи без эпика замените `<integration-branch>` на обязательный `base_branch` из `.harness/project.json`. Coordinator вместо этого создаёт [worktree](worktrees.md) задачи командой `coordinator.py worktree create` (см. `.harness/skills/implement/references/issue-worktree.md`, ставится с `engineering-suite`; [перевод](../skills/implement.md#issue-worktree)); `git push -u` на шаге 2 затем задаёт upstream.
   * **Связанная ветка GitHub:** если трекер — GitHub, до команды выше создайте ветку на remote как связанную ветку тикета: `gh issue develop <ID> --name feature/issue-<ID>-<slug> --base <integration-branch>`. `gh issue develop` записывает ветку в `linkedBranches` тикета. Если PR идёт не в default branch (`integration/*`, `release/*`), GitHub оставляет `closingIssuesReferences` и раздел Development этого PR пустыми, пока шаг 6 явно не свяжет PR через `addCloseIssueReferences`: ключевое слово закрытия связывает PR, только если он идёт в default branch. Затем получите ветку и переключитесь на неё: `git fetch origin feature/issue-<ID>-<slug> && git switch -c feature/issue-<ID>-<slug> --track origin/feature/issue-<ID>-<slug>`; coordinator передаёт в `worktree create` параметр `--base origin/feature/issue-<ID>-<slug>`. Если `gh issue develop` отказывает, потому что ветка уже есть, оставьте эту ветку и сообщите разработчику, что тикет к ней не привязан. В GitLab ссылка на тикет в описании MR связывает MR с issue, поэтому действует обычная команда.
2. **Push после создания ветки.**
   * Сразу после создания ветки отправьте её в удалённый репозиторий (`origin`), чтобы она там существовала: `git push -u origin feature/issue-<ID>-<slug>`.
   * Песочница может держать `.git/config` доступным только на чтение. Тогда `git push -u` отправляет ветку, но не может записать upstream (`could not lock config file`). Это нормально: вместо upstream-ветки сравните отправленный SHA с выводом `git ls-remote origin refs/heads/feature/issue-<ID>-<slug>`.
3. **Реализация и контроль качества (TDD).**
   * Пишите код сначала с тестов (TDD) и запускайте локальные тесты перед каждым коммитом.
   * **Фрагмент changelog:** тикет, который меняет поведение для пользователя, добавляет в тот же diff `changelog.d/<issue>.md`: front-matter `bump` (`patch`, `minor` или `major`) и `category` (раздел Keep a Changelog), затем одну запись changelog с `(#<issue>)` в конце. Тикету, который меняет только документацию, фрагмент не нужен. PR тикета не правит `CHANGELOG.md` и не меняет версию в файлах версии.
4. **Коммиты.**
   * Коммиты делаются только в текущую ветку задачи. Перед первой правкой и перед каждым коммитом проверяйте, что текущая ветка соответствует `branch_pattern` и не является `base_branch`, `integration/*` или `release/*`.
   * Сообщения коммитов следуют стандарту **Semantic Commit Messages** (например, `feat: ...`, `fix: ...`, `refactor: ...`).
5. **Непрерывный push.**
   * Отправляйте коммиты в удалённый репозиторий (`origin`) и во время реализации, и после исправления замечаний code-review: `git push origin feature/issue-<ID>-<slug>`. Не оставляйте готовые коммиты только в локальном репозитории.
6. **Интеграция (Pull Request).** *(Локальный markdown-трекер: пропустите этот шаг и шаг 7, см. «Сначала задача» выше; [`/to-pull-requests`](../skills/to-pull-requests.md) переводит `**Workflow:**` задачи в `done` после подтверждения merge разработчиком.)*
   * Сначала запустите скилл [`qa-gate`](../skills/qa-gate.md) (как ссылаться на задачи, см. соглашения «When a skill says…» в [issue-tracker.md](issue-tracker.md)) и продолжайте, только если он прошёл. Проект с opt-in backend-оркестрации вместо этого проверяет принятые доказательства QA точного SHA, как описывает шаг 3 `/to-pull-requests`.
   * **Подтвердите перед открытием.** Затем, до создания PR, явно спросите разработчика, готова ли ветка стать pull request, и назовите в вопросе результат QA. Не запускайте `gh pr create` и не отправляйте POST-запрос `glab api` к `merge_requests`, который открывает MR, только потому, что реализация, тесты и code-review завершены. Дождитесь явного согласия. Молчание или сам факт, что задача в остальном завершена, согласием не считаются.
   * Если шаблон тела PR в [§3](#3-pr-body-template) сложнее короткой сводки, следуйте ему напрямую. Разработчик может вместо этого настроить и запустить [`pr-composer`](pr-composer.md) вручную в приложении для кодинга: передайте ему `.harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md`, этот же путь укажите в `--body-file` (`--description-file` на GitLab) ниже и удалите файл только после успешного создания PR/MR.
   * PR/MR создаётся через CLI из checkout ветки задачи с явной целевой веткой: без неё оба CLI берут default-ветку. `<target-branch>` равен integration-ветке эпика, `release/X.Y` для hotfix или `base_branch` для задачи без эпика. Метку `pr::ticket` получает каждый PR задачи — и в `integration/*`, и в `base_branch` для задачи без эпика. `<type-label>` — единственная метка `type::*` задачи ([triage-labels.md](triage-labels.md)); если её нет или их несколько, агент останавливается и спрашивает разработчика, какой тип поставить. Выводить тип из заголовка или diff агент не должен:
     * **GitHub:** `gh pr create --base <target-branch> --head <issue-branch> --title '<title>' --label pr::ticket --label <type-label> --body-file <path>`.
     * **GitLab:** `GITLAB_HOST=<host> glab api projects/<project-id>/merge_requests -X POST -f source_branch=<issue-branch> -f target_branch=<target-branch> -f title='<title>' -f labels='pr::ticket,<type-label>' -F description=@<path>` (`<host>` и `<project-id>` определены в [issue-tracker.md](issue-tracker.md) → GitLab → Conventions). `glab mr create` пишет в `.git/config` до запроса к API, поэтому падает, если песочница держит этот файл доступным только на чтение.

     Держите `<title>` в одинарных кавычках и записывайте каждый апостроф в нём как `'\''` в POSIX shell или как `''` в PowerShell. Тело берётся из файла (см. §1, «Тело из файла, а не в команде»); inline `--body` или `--description` не используйте. GitLab печатает URL MR `.../-/merge_requests/<iid>`: называйте MR как `!<iid>`, а задачу как `#<iid>`, потому что GitLab нумерует их отдельно. На GitHub оба называются `#<n>`.
   * **Связь с тикетом на GitHub (Development).** После успешного `gh pr create` отдельными вызовами CLI проверьте PR и при необходимости свяжите его с тикетом в разделе Development: `gh pr view <n> --json id,closingIssuesReferences`. Если `<ID>` уже есть в `closingIssuesReferences`, мутация не нужна. Иначе прочитайте node ID тикета (`gh issue view <ID> --json id --jq .id`) и вызовите `gh api graphql -f query='mutation($issueId: ID!, $prId: ID!) { addCloseIssueReferences(input: {issueId: $issueId, pullRequestIds: [$prId]}) { issue { number } } }' -f issueId="<issue-id>" -f prId="<pr-id>"`. Этот вызов нужен для целей, отличных от default branch (`integration/*`, `release/*`): там GitHub игнорирует ключевые слова закрытия, а `gh issue develop` заполняет только `linkedBranches`. Если прочитать один из ID или вызвать `addCloseIssueReferences` не удалось, оставьте открытый PR, выведите понятное предупреждение, что связь с тикетом в Development не добавлена, и продолжайте; удалённый файл тела восстанавливать не нужно.
   * **Футер задачи.** Дочерний PR нацелен на integration-ветку эпика. Перед написанием тела определите default-ветку репозитория через CLI трекера: на GitHub `gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`, на GitLab поле `default_branch` в `GITLAB_HOST=<host> glab api projects/<project-id>`. `Closes #<ID>` используйте только если целью PR/MR является эта default-ветка; иначе пишите `Related to #<ID>`. GitHub игнорирует закрывающие ключевые слова для любой другой целевой ветки. GitLab закрывает задачу по закрывающему шаблону (шаблон по умолчанию принимает `Closes #<ID>`), только если MR или коммит попадает в default-ветку проекта: MR в `integration/*` или в любую другую ветку ничего не закрывает, а `Related to #<ID>` закрывающим шаблоном не является. Проект может отключить это автозакрытие настройкой «Auto-close referenced issues on default branch», а сам шаблон меняет только администратор self-managed инстанса, поэтому после merge в default-ветку состояние задачи всегда проверяется (шаг 7). Интеграционный PR шага 8 — отдельное действие, дочерние PR он не заменяет.
   * **Обязательное требование.** Тело pull request ОБЯЗАНО следовать шаблону из [§3 «Шаблон тела PR»](#3-pr-body-template) ниже.
7. **Human QA и Merge.**
   * Когда PR/MR открыт, верните ссылку на него (на GitLab ещё и в виде `!<iid>`) и явно спросите разработчика, хочет ли он сам проверить изменение, прежде чем оно будет считаться готовым. Молчание не считайте одобрением.
   * **Если разработчик подтверждает:** сообщите, что PR готов, и остановитесь. Merge не делайте: его всегда выполняет разработчик вручную.
   * **Если разработчик просит изменений или пояснений:** устраните их новыми коммитами в той же ветке (повторите шаги 3–5: реализация, коммит, push), затем спросите снова. Повторяйте, пока разработчик не подтвердит.
   * **Закройте задачу после merge.** Единственный триггер: разработчик подтвердил, что PR/MR слит. Эти шаги выполняет разработчик, когда работает один; агент может выполнить их только после того, как разработчик подтвердил merge в активной сессии. Сначала докажите merge по состоянию PR/MR, а не по истории Git: после squash- или rebase-слияния коммитов ветки нет в истории цели. На GitHub: `gh pr view <n> --json state,baseRefName,headRefOid` (`state` равен `MERGED`, `baseRefName` равен ожидаемой цели, `headRefOid` равен `git rev-parse <branch-name>`). На GitLab: `glab mr view <iid> -R <project-url> -F json` (`state` равен `merged`, `target_branch` равен ожидаемой цели, `sha` равен `git rev-parse <branch-name>`). Если слияния в эту цель не было или SHA различаются, оставьте задачу открытой с прежней меткой и сообщите разработчику. Затем замените `status::in-progress` на `status::done` ([issue-tracker.md](issue-tracker.md) → Replace the status label; на GitLab прежняя метка снимается явно через `--unlabel`) и проверьте, что на задаче ровно одна метка `status::*`. Метка ставится до явного закрытия; если `Closes #<ID>` позволяет трекеру закрыть задачу при merge, поставьте её сразу после проверки закрытия. Затем:
     * **`Related to #<ID>`:** закройте задачу явно. На GitHub: `gh issue close <ID> --reason completed`; на GitLab: `glab issue close <ID> -R <project-url>`. `glab issue close` не принимает комментарий, поэтому опубликуйте закрывающий комментарий заранее через notes API (§1).
     * **`Closes #<ID>`:** проверьте, что трекер закрыл задачу. На GitHub: `gh issue view <ID> --json state` (`state` равен `CLOSED`); на GitLab: `glab issue view <ID> -R <project-url> -F json` (`state` равен `closed`). GitLab закрывает её асинхронно после merge, поэтому если там всё ещё `opened`, прочитайте состояние ещё раз; если задача по-прежнему открыта, закройте её явной командой выше и объясните разработчику, почему трекер этого не сделал.

     Задачу закрывают сразу после подтверждённого merge и в `integration/*`, чтобы снимались нативные связи `blocked_by`; до интеграционного PR она открытой не остаётся. Не закрывайте задачу, когда её PR/MR только открылся или закрылся без merge.
8. **Интеграционный PR (integration/* → base_branch или другая integration/*).** Когда все дочерние задачи эпика слиты и закрыты, разработчик просит интеграционный PR. Запустите `/to-pull-requests --release <epic>`, при необходимости с `--target <branch>`: по умолчанию цель — `base_branch`, иначе другая ветка `integration/*`. Режим проверяет, что все дочерние задачи закрыты, запускает полный `qa-gate` на голове integration-ветки в её чистом checkout или своём worktree, а в проекте с opt-in `backend-orchestration` также запрашивает Release Gate (`integration next`) для пары `{candidate_sha, target_sha}`. Он сверяет критерии эпика с результатами проверок на том же SHA, пишет тело по §3 со строкой на каждый дочерний PR без закрывающих слов перед дочерними ссылками и после такого же отдельного подтверждения открывает PR/MR с меткой `pr::integration` и без метки `type::*`. Футер — `Closes #<epic>` только для цели `base_branch`, иначе `Related to #<epic>`. Режим никогда не коммитит в integration-ветку: упавшая проверка становится новой дочерней задачей. После того как разработчик подтвердит merge в `base_branch`, эпик закрывается (для `Closes #<epic>` в ветку по умолчанию это проверяется, иначе эпик закрывается явно), его `status::specs` заменяется на `status::done`, и предлагается `/delivery-stats <epic>`; merge в другую `integration/*` оставляет эпик открытым. В обоих случаях режим удаляет только созданный им worktree и не удаляет integration-ветку: он спрашивает разработчика, нужна ли ветка для следующего эпика. Merge по-прежнему делает разработчик, как в шаге 7. Интеграционный PR не правит `CHANGELOG.md` и версию: фрагменты эпика переходят в `base_branch` как есть.
9. **Выпуск релиза (`/release [--line X.Y]`).** Момент выпуска выбирает разработчик; одна версия может собрать несколько тикетов. [`/release`](../skills/release.md) выпускает `base_branch`, а с `--line X.Y` — `release/X.Y`. Он вычисляет версию (текущая версия ветки, поднятая на наибольший уровень её фрагментов) и показывает её вместе со всеми фрагментами; без фрагментов он останавливается. После первого подтверждения он создаёт тикет «Выпуск vX.Y.Z» (`type::chore`) и его issue-ветку от выпускаемой ветки, собирает фрагменты в секцию `## [X.Y.Z] - <дата>`, удаляет их и поднимает версию во всех файлах версии. PR выпуска в выпускаемую ветку он открывает только после второго, отдельного подтверждения. PR выпуска сливается только после полного прогона на его финальном SHA: полный `qa-gate` и полный CI; evidence с выбором `ticket-impact` выпуск не подтверждает. После merge, который делает разработчик, workflow публикации ставит на merge-коммит тег `vX.Y.Z` и публикует релиз; выпуск старой линии не помечается Latest.
10. **Sync-PR (`pr::sync`).** После merge и тега выпуска из `release/X.Y` `/release` предлагает Sync-PR из `release/X.Y` в `base_branch`, а после его merge — Sync-PR из `base_branch` в каждую открытую `integration/*`, и никогда напрямую из release-ветки в `integration/*`. Каждый Sync-PR открывается только после своего подтверждения, несёт `pr::sync` и не несёт `type::*`, не содержит закрывающих ключевых слов и не закрывает тикетов. Конфликты разбирает существующий маршрут разрешения конфликтов. Merge остаётся ручным. Следующий релиз `base_branch` считает версию от файлов версии, пришедших через Sync-PR, а не от своего последнего тега.

### 3. Шаблон тела PR { #3-pr-body-template }

Каждое тело PR (или MR) ОБЯЗАНО начинаться с приведённого ниже HTML-комментария дословно. Комментарий одинаков для любого языка проекта. Трекер его не отображает; это чек-лист для автора и навигатор для ревьюера. После комментария напишите семь разделов для фактического изменения; пункты комментария по порядку соответствуют заголовкам разделов. Передавайте тело через `--body-file` (`--description-file` на GitLab), как требует §1.

```html
<!--
This commented block in the Pull Request body serves as a checklist for the author and a navigator for the reviewer. Each item should give a clear picture of the change's context.

1. Summary
A short summary of the end goal this pull request achieves. Reading only this point, the reviewer should understand the gist of the PR without diving into the code.

2. Affected parts of the project
The modules, architectural layers, services, or databases that were changed.

3. Business logic
Which business rules were added, changed, or removed. How the system should now behave from a business perspective.

4. What changed
A technical description of the implementation — patterns used, classes/interfaces added, signature changes.

5. Verification
How the functionality was tested (unit, integration, e2e, manual) — use the `qa-gate` result or the accepted QA evidence named by `/to-pull-requests`, with each `Action -> Verify` criterion of the ticket and its result.

6. Not verified & risks
Edge cases not covered by tests, potential performance issues, remaining workarounds.

7. Integration
What needs to happen when deploying to other environments — DB migrations, new env vars, dependencies on other PRs.
-->
```

Язык заголовков разделов берите из поля `language` в `.harness/project.json` (по умолчанию `ru`). Заголовки выводятся на языке проекта: скопируйте заголовки блока этого языка дословно.

Если в `.harness/project.json` есть `pr_checklist`, раскройте каждый относящийся к изменению пункт в подходящем разделе тела и приведите доказательство из проекта. Пункты о выкладке и развёртывании идут в раздел 7. Пункт без доказательства отметьте в разделе 6. Обязательный комментарий в начале, разделы и футер тикета сохраняются.

**`language: ru`**:

```markdown
## Итог

## Затронутые части проекта

## Бизнес-логика

## Что изменено

## Проверка

## Не проверено и риски

## Интеграция

<!-- Выбрать ровно один footer: `Closes #<ID>` для PR в default branch; `Related to #<ID>` для любого другого target. -->
Related to #<ID>
```

**`language: en`**:

```markdown
## Summary

## Affected parts of the project

## Business logic

## What changed

## Verification

## Not verified & risks

## Integration

<!-- Choose exactly one footer: `Closes #<ID>` for a PR targeting the default branch; `Related to #<ID>` for every other target. -->
Related to #<ID>
```

## Смотрите также {#see-also}

- [Трекер задач](issue-tracker.md): команды GitHub, GitLab и локального трекера.
- [Метки триажа](triage-labels.md): значения меток и переходы между состояниями.
- [/to-pull-requests](../skills/to-pull-requests.md): проверка ветки, открытие PR и закрытие тикета.
- [block-direct-master](../hooks/block-direct-master.md): какие коммиты и push в защищённые ветки блокируются.
- [check-branch-name](../hooks/check-branch-name.md): как проверяется имя ветки задачи.
- [Выпуск версии](../guides/release.md): как настроить фрагменты changelog и выпустить версию своего проекта.
