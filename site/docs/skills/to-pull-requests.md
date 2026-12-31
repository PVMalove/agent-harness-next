# /to-pull-requests — PR, закрытие тикета и интеграционный PR

Запускайте `/to-pull-requests <ticket>` вручную (в Codex используйте `$to-pull-requests`) после того,
как [`/implement`](implement.md) или [`/fast-implement`](fast-implement.md) запушил issue-ветку. Навык открывает PR/MR только после вашего
отдельного подтверждения. После того как вы подтвердите merge, он закрывает тикет, разблокирует
зависимые тикеты и убирает [worktree](../concepts/worktrees.md). Сам навык никогда не делает merge.

## Повторный вход

Подтверждение merge обычно приходит в другой сессии. Шаг 0 ищет PR/MR текущей ветки
(`gh pr list --head <branch> --state all`, на GitLab `glab mr list --source-branch <branch>`):
без PR навык начинает с шага 1, при открытом PR переходит к проверке и handoff, а при слитом — к
проверкам merge, закрытию тикета и очистке.

## PR дочернего тикета

1. Целевая ветка — это `--target <ветка>`, если флаг задан; иначе цель [bugfix batch](../guides/fix-bug.md) тикета,
   который вёл [`/fix-bug`](fix-bug.md); иначе `## Integration Branch` тикета или строка `**Integration branch:**`
   локального тикета, а без них — `base_branch`. Если `--target` расходится с целью bugfix batch,
   навык останавливается. Цель `release/*` допустима только для тикета [`type::hotfix`](../reference/labels.md), а тикет
   `type::bug` из bugfix batch уходит только в `integration/*`. Из тикета берётся и его единственная метка `type::*`:
   если её нет или их несколько, навык останавливается и спрашивает тип, а не выводит его из заголовка
   или diff.
2. Ветка должна быть чистой, соответствовать `branch_pattern`, не быть веткой `release/*` и совпадать
   со своей upstream-веткой.
   Если песочница закрыла `.git/config` на запись, `git push -u` не записывает upstream; тогда навык
   сверяет `HEAD` с SHA из `git ls-remote origin refs/heads/<ветка>`. По той же причине PR на GitHub
   открывается с явным `--head <ветка>`, а MR на GitLab — запросом
   `glab api projects/<project-id>/merge_requests -X POST`, потому что `glab mr create` пишет
   `.git/config` до запроса к API.
3. Сначала QA, потом подтверждение. Без opt-in backend-оркестрации и для `pipeline::fast` навык
   запускает [`/qa-gate`](qa-gate.md). В opt-in-проекте он проверяет принятые доказательства QA точного SHA и
   вызывает [`integration next`](../guides/orchestration/publish.md) по `references/integration-route.md`, часть A, а не перезапускает QA.
4. Тело PR пишется по шаблону [`git-workflow.md`](../agents/git-workflow.md) §3 из тикета и доказательств проверки, а не только по
   diff. В разделе «Проверка» каждый критерий `Action -> Verify` указан с командой и результатом;
   критерий без доказательства попадает в «Не проверено и риски». `Out of scope` тикета и Non-Goals
   эпика показывают, чего PR намеренно не меняет. Футер (`Closes #<ID>` или `Related to #<ID>`)
   выбирается по `.harness/instructions/git-workflow.md` §2, шаг 6 → Ticket footer; навык не копирует это правило.
5. Отдельный вопрос о готовности называет результат QA, а в opt-in-проекте — `candidate_sha`,
   `target_sha` и `qa_source`. Метаданные PR подчиняются правилу «Project-Only Metadata» из §1.
   PR получает метки `pr::ticket` и `type::*` тикета; `pr::ticket` ставится и PR тикета без эпика в
   `base_branch`. По меткам PR тикета отличается от интеграционного PR и фильтруется по типу.
6. Отчёт `task-report::required` публикуется в формате `## Completion report` из
   [`project-memory.md`](../concepts/memory.md), иначе `memory sync` его пропустит.
7. На GitHub навык связывает открытый PR с тикетом в поле `Development`, если трекер не сделал этого сам:
   например, для PR в `integration/*` или `release/*`. При неудаче навык только предупреждает и
   продолжает работу.
8. После открытия PR в opt-in-проекте часть B `references/integration-route.md` собирает CI через
   `integration collect-ci` или запускает `integration local-qa`. При включённом
   `verification_plan_policy.ticket_diff_selection` PR тикета в `integration/*` подтверждается
   прогоном своего diff (`ticket-diff`, CI `verify-light`), а причина `light_check` никогда не
   подтверждает пару `full`. Пару тикета bugfix в `integration/*` или `release/*` подтверждает
   evidence `ticket-impact` его batch, а пару в `base_branch` — только `full`.

## После merge

Навык доказывает merge по состоянию PR/MR (слит в ожидаемую цель, head SHA равен SHA ветки), а не по
истории Git, и для opt-in проверяет дерево merge-коммита (`--merge-commit`, `merge-tree-mismatch`).
Затем он заменяет `status::in-progress` на `status::done`, закрывает тикет или проверяет его автозакрытие командами из
`.harness/instructions/git-workflow.md` §2, шаг 7 → Close the ticket after merge, и переводит в
`status::ready` тикеты, у которых больше нет открытых блокеров. Черновики `docs/tasks/` тикетами не
считаются. Метка `status::done` ставится до явного закрытия, а если тикет закрыл трекер по
`Closes #<ID>`, — сразу после проверки закрытия. Тикет закрывается сразу после слияния в
`integration/*`, не дожидаясь интеграционного PR, чтобы снимались нативные связи `blocked_by`.
В opt-in-проекте batch тикета без эпика, слитого в `base_branch`, навык помечает на удаление командой
`batch mark-delete --after-merge --merge-commit <sha>` и называет помеченные и пропущенные batch; отказ
команды не открывает тикет заново. Управляемый worktree удаляется через `coordinator.py worktree remove`, worktree сессии —
инструментом рантайма. Если песочница не даёт удалить worktree, навык отдаёт команду вам.

Локальную ветку навык удаляет только после доказанного merge и вашего согласия. Для PR/MR merge
доказывает сам PR: состояние «слит» и совпадение его head SHA с веткой, потому что после squash или
rebase `git branch -d` не видит слияния. Ветку удаляет [`harness branch-delete <repo> <branch-name>`](../reference/cli.md):
команда отказывает, если ветка не подходит под `branch_pattern`, открыта в worktree или её вершина
недостижима из `origin` и не совпадает с head слитого PR/MR. Для локального трекера без PR ветку
удаляет `git branch -d` после проверки `git merge-base --is-ancestor`. Если PR не слит или SHA
различаются, ветка остаётся. Ветку на `origin` навык удаляет `git push origin --delete <branch-name>` после той же
проверки и вашего согласия; если хук проекта блокирует команду, навык называет причину и отдаёт команду вам.
Когда
закрыт последний дочерний тикет эпика, навык предлагает `/to-pull-requests --release <epic>`.

## Интеграционный PR (`--release <epic>`)

Режим по `references/release.md` открывает интеграционный PR integration-ветки эпика в `base_branch`
или, с `--target <branch>`, в другую ветку `integration/*`. Он проверяет, что все дочерние тикеты
закрыты, и запускает полный `/qa-gate` на голове integration-ветки в её чистом checkout или в своём
worktree. В opt-in-проекте интеграционный PR проходит тот же [Release Gate](../guides/qa-gate.md), что и PR тикета:
`integration prepare --ticket "#<epic>" --branch "<integration-branch>"` записывает пару «голова
integration-ветки → целевая ветка» (для другой `integration/*` — с `--target`), а `integration next`
ведёт её через `confirm-pr`, проверку CI или локального QA этой пары и `handoff`. Такая пара всегда
требует полной проверки, а сдвиг головы или цели даёт новую пару. Ветку `integration/*` харнесс не
переписывает: при сдвиге цели её чинят дочерним тикетом и снова запускают `integration prepare`.
Критерии эпика сверяются с результатами проверок на том же SHA. Обязательны все
критерии эпика: если хотя бы один не подтверждён, навык сообщает причину и ждёт, пока пробел устранят.

PR получает метку `pr::integration` и не получает `type::*`, потому что собирает тикеты разных типов.
`pr::integration` ставится любому PR с head-веткой `integration/*`, в том числе в другую
`integration/*`. В теле перечислены дочерние PR без закрывающих слов и результаты по критериям
эпика; дочерний тикет, закрытый с `resolution::wontfix`, PR не имеет и перечисляется отдельно. Футер —
`Closes #<epic>` только для цели `base_branch`, иначе `Related to #<epic>`. Подтверждение открытия
отдельное и действует для проверенного SHA; merge делаете вы.

После подтверждённого merge в `base_branch` навык закрывает эпик, заменяет его `status::specs` на
`status::done` и предлагает [`/delivery-stats <epic>`](delivery-stats.md). Если у эпика нет `status::specs` или меток
`status::*` несколько, навык останавливается и спрашивает вас. Merge в другую `integration/*`
оставляет эпик открытым. Навык удаляет только созданный им worktree и не удаляет integration-ветку: он спрашивает,
нужна ли она для следующего эпика, и при отказе отдаёт вам команды удаления. `CHANGELOG.md` и версию
проекта этот режим не меняет.

На локальном markdown-трекере PR нет: режим проверяет, что у всех тикетов в `.scratch/<feature>/issues/`
стоит `**Workflow:** done`, показывает результаты по критериям вместо тела PR и просит вас слить
integration-ветку в целевую. После подтверждения он проверяет слияние через
`git merge-base --is-ancestor` и предлагает `/delivery-stats`.

![Продолжение PR после принятой публикации](../diagrams/previews/pr-continuation.workflow.png)

[Исходный SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/to-pull-requests/SKILL.md)

## Смотрите также {#see-also}

- [Git workflow](../agents/git-workflow.md): правила веток, коммитов, PR и закрытия тикета.
- [Публикация и PR](../guides/orchestration/publish.md): путь от принятого QA до merge и проверки пары SHA.
- [Hook require-qa-gate](../hooks/require-qa-gate.md): почему PR не открывается без пройденных проверок.
- [Субагент pr-composer](../agents/pr-composer.md): как заполняется тело PR.
- [/delivery-stats](delivery-stats.md): во что обошёлся закрытый эпик.
- [Справочник меток](../reference/labels.md): значение каждой метки и кто её ставит.
