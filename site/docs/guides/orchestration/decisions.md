# Решения и повторы

Сначала прочитайте decision packet. Он связывает отчёт, candidate SHA и допустимые следующие действия. Для повтора нужен подходящий маршрут, и смена причины не должна скрывать дефект проекта.

[Обзор оркестрации](../../backend-orchestration.md)

## Маршрутизация `retry` и решение `abandon` {#retry-abandon}

`batch decide --decision retry` больше не означает «снова developer». Coordinator сохраняет на
решении routing record: `route`, `previous_role`, `reason_category`, `next_role`, `next_action`,
`rationale` и `candidate_commit` (пока он не изменился). Причину coordinator определяет только по
структурированным данным report: outcome, findings, severity осей Standards и Spec, упавшие проверки
и то, изменился ли candidate. Свободный текст `blockers` и `output` coordinator не классифицирует.
Явную причину можно передать через `--reason-category` (`code`, `requirements`, `candidate-change`,
`verification-infrastructure`, `transport`, `context-pressure`, `tooling`, `block-bypass`,
`unknown`), но она не отменяет найденный finding. Rate limit, недоступная обёртка Bash или WSL и
сбой транспорта считаются операционным evidence (`verification-infrastructure` или `transport`), а
не code finding. Context limit даёт `context-pressure`, только если для отчитавшегося dispatch
записано наблюдение `context_pressure` уровня `critical` (см. ниже). Голое утверждение даёт
`unknown`.

**Домены отказа.** Каждый routing record содержит `failure`: ровно один домен
(`environment_preparation`, `infrastructure`, `policy`, `tooling`, `code_test`, `timeout`,
`cancelled`, `unknown`) с доказательством этого домена в полях `domain`, `method`, `matched` и
`source`. `method` принимает значения:

- `structured`: поле отчёта, стадии или runtime;
- `heuristic`: текстовый шаблон, который никогда не доказывает `code_test`;
- `approver`: домен назвал человек или политика;
- `fallback`: всегда означает `unknown`.

Домен `code_test` доказывают:

- находка в review;
- severity warning или blocker на оси;
- явный retry, который назначил reviewer;
- упавшая проверка;
- открытый carried item;
- подтверждённый дефект проекта при подготовке QA;
- отчёт conflict-resolver с `resolver.cause: task-defect`;
- отчёт разработчика с `outcome: blocked` и структурированным `scope_extension`, пути которого
  scope batch уже содержит (категория причины `requirements`);
- сдвинутый candidate (он изменился после закрепления dispatch).

Сдвинутый candidate coordinator считает `code_test` намеренно: ledger доказывает, что изменилась
сама работа. Поэтому маршрут остаётся developer retry и тратит бюджет, как до появления доменов.
Подсказка `retry_reason_classifier` доказательством не считается. Она не заменяет
структурированный факт отчёта, и без такого факта домен остаётся `unknown`.

Остальные домены следуют из фактов. Структурированный `tooling_blocker` даёт `tooling`,
подтверждённый сбой окружения QA даёт `environment_preparation`, записанное наблюдение
`context_pressure` уровня `critical` даёт `infrastructure`, `block-bypass` даёт `policy`. Всё, что не
подтверждает ни один структурированный факт, получает `unknown`, но никогда `code_test`.

Только retry с доменом `code_test` расходует `retry_policy.max_developer_retries`. Домены
`infrastructure`, `environment_preparation`, `policy`, `tooling`, `timeout`, `cancelled` и `unknown`
его не расходуют никогда. Для остановки `budget-exhausted` coordinator тоже считает только developer
retry с доменом `code_test`.

Coordinator отказывает в developer retry по отчёту code-review, qa, verification или publish, если
домен не `code_test`. Отказ содержит `failure`.
`batch decide --decision retry` возвращает `failure` и remedy и ничего не пишет. При
`approval_policy: auto` тот же отказ становится остановкой `no-automatic-route`/`unknown-reason`, и
её evidence сохраняет `failure`. Та же остановка завершает автоматический developer retry с доменом
`unknown`: такой retry не тратил бы бюджет и шёл бы без ограничения.

Approver доказывает домен `code_test` категориями `--reason-category code`, `requirements` или
`candidate-change`. Ещё он может запросить developer retry через `--retry-role developer`, в том
числе для отчёта code-review, qa или verification, заблокированного инструментом. Оба варианта
доказывают домен `code_test` как `approver` и расходуют бюджет. Исключение: `tooling-retry`. С
`--retry-role developer` такой retry стадии developer сохраняет домен `tooling` и ничего не
расходует. Остальные `tooling-retry` тоже не расходуют бюджет. Решение, записанное до появления
доменов, не содержит `failure`, и для него действует прежнее правило.

| Стадия отчёта | `accept` | `retry` | `block` / `fail` | `abandon` |
| --- | --- | --- | --- | --- |
| architect | developer | новый architect | terminal | `abandoned` |
| developer | risk assessment | `developer-retry` продолжает непринятый candidate этого report (`snapshot_commit` равен его `commit_sha`); retry создаёт новый candidate, и тот получает новую оценку риска; бюджет расходуется только при домене `code_test`; если закрытый список перенесённых пунктов не пуст, маршрут `fix-forward` | terminal | `abandoned` |
| verification | risk assessment | `developer-retry` при домене `code_test`, иначе отказ | terminal | `abandoned` |
| code-review | qa | новый code-review на том же `candidate_commit`, если report `blocked`, причина `verification-infrastructure`/`transport`/`context-pressure`, findings пусты, обе оси без findings, нет упавших проверок и candidate не менялся; в остальных случаях `developer-retry` при домене `code_test` (если закрытый список перенесённых пунктов не пуст, `fix-forward`), при другом домене отказ | terminal | `abandoned` |
| qa | publish | новый qa на том же SHA при том же условии (QA остаётся read-only); дефект или новый candidate ведут в `developer-retry` при домене `code_test`, иначе отказ | terminal | `abandoned` |
| publish | `completed` | новый publish на том же принятом SHA при `verification-infrastructure`/`transport`/`context-pressure`; `developer-retry` при домене `code_test`, если candidate должен измениться; иначе отказ | terminal | `abandoned` |

`code`, `requirements` и `candidate-change` ведут в `developer-retry`, если домен `code_test`
доказан. `unknown`, противоречивая или неподтверждённая причина дефект кода не доказывает. В ручном
пути стадия developer тогда повторяется через `developer-retry` без расхода бюджета, а в
автоматическом политика такой retry останавливает. Стадии code-review, qa, verification и publish
получают отказ (см. «Домены отказа»).

Повторить read-only стадию на том же SHA могут только три операционные категории, и только если
findings пусты, candidate не менялся и нет blocker по scope или требованиям. Повтор на том же SHA
создаёт новый неизменяемый dispatch: новый dispatch ID, повторная проверка свежести Context Package
и собственное явное approval при `manual_all`. Прежние brief, report и blocker остаются audit
evidence. Фиктивные и пустые коммиты не используются, и для нового candidate всегда нужна новая
оценка риска. `block` и `fail` сами retry не запускают. `--retry-role developer` принудительно
выбирает developer retry там, где coordinator иначе повторил бы ту же роль на том же SHA.

`tooling` выделена в отдельную операционную категорию: hook, классификатор безопасности или ledger
заблокировал законное действие роли. Coordinator присваивает её только по структурному полю
`tooling_blocker` (`tool`, точная `command`, `message`) в report с `outcome: blocked`. Категорию не
должны перекрывать finding, упавшая проверка, сдвинутый candidate или developer-категория. Явная
`--reason-category tooling` без этого поля даёт `unknown`. Другая названная операционная категория
идёт своим прежним маршрутом. Маршрут `tooling` на любой стадии называется `tooling-retry`: новый
dispatch той же стадии на том же SHA (architect, verification, code-review, qa или publish). Для
developer это `developer-retry`, который продолжает его последний коммит. Этот коммит
записывается в `candidate_commit` routing record. В таблице выше «три операционные категории»
по-прежнему означают `verification-infrastructure`, `transport` и `context-pressure`.

Если hook заблокировал именно `git commit` developer, developer ничего не откатывает. Он добавляет
в `tooling_blocker` поле `uncommitted_files`: непустой список без повторов, где каждый путь записан
так, как его печатает Git, и лежит внутри зоны записи. `commit_sha` при этом указывает на последний
коммит developer, и перезапуск `tooling-retry` наследует эти изменения. `dispatch preflight`
закрепляет HEAD на последнем коммите developer. Грязный worktree он допускает, только если
незакоммиченные пути (без состояния coordinator и sandbox-каталогов инструментов) точно совпадают
со списком из report и лежат в зоне batch. Лишний, недостающий или лежащий вне зоны файл preflight
отклоняет, а сообщение и remedy называют каждое расхождение. Чистый worktree без списка проходит,
как раньше. Для остальных dispatch preflight не проверяет worktree на незакоммиченные изменения.

`block-bypass` означает, что read-only роль (code-review, qa или verification) обошла блокировку
hook или инструмента вместо остановки с `tooling_blocker`. Эту категорию называет только approver.
Report с нарушением не считается evidence: его findings, упавшие проверки и outcome не влияют на
маршрут. В `developer-retry` по-прежнему ведёт только сдвинутый candidate. Маршрут называется
`bypass-rerun`: новый dispatch той же стадии на том же SHA (для verification на её
зарегистрированном candidate) без нового candidate commit. `batch decide` требует `--note` с
описанием нарушения, а сам report не принимается и не закрывается через override-warning. Для нового
dispatch всегда нужно явное approval (`--approved-by`) при любой `approval_policy`, кроме
`auto` и `auto_pilot`.
`bypass-rerun` не расходует `retry_policy.max_developer_retries`. Для architect, developer и publish
`block-bypass` отклоняется: такой report по-прежнему получает `retry` с developer-категорией
(`code`, `requirements`, `candidate-change`) или `block`.

Retry непринятого developer report продолжает его историю. Пока batch ждёт этот `developer-retry`,
coordinator берёт candidate из неизменяемого report (`commit_sha`, сверенный по hash) и закрепляет на
нём `snapshot_commit` нового developer dispatch. Worktree не откатывается ни к base, ни к более
старому принятому candidate. `commit_map` retry считает только коммиты поверх `snapshot_commit`.
Каждый новый коммит закрывает ровно одну отдельную запись плана, а `dod_coverage` и
`divergence_justification` в retry-отчёте отклоняются.

По умолчанию `dispatch propose` и `create` вызывают без `--candidate-commit`. Тогда brief получает
`candidate_commit: null` и не требует оценки риска, как developer retry после code-review. Чтобы
привязать этот SHA к transition digest, передайте `--candidate-commit <commit_sha>`. Тогда до
`dispatch propose` и `create`, пока batch в `awaiting-approval`, нужна `risk assess` для того же SHA.
Такая оценка служит только evidence. `next_action` остаётся `developer-retry`, `required_next_role`
и требование нового candidate сохраняются, code-review и QA не открываются. `risk assess` для
другого SHA отклоняется. Retry-report с тем же SHA не принимается. Retry после code-review, qa или
publish по-прежнему закрепляет `snapshot_commit` на последнем принятом developer candidate.

Fix-forward остаётся маршрутом существующего developer-retry, а не новым переходом. Решение `retry`,
которое ведёт в `developer-retry`, записывает в routing record `retry_item_ids`: закрытый, возможно
пустой список перенесённых пунктов для brief developer-retry. В список входят:

- при retry code-review: открытые `coordinator-finding`, находки осей Standards и Spec этого review
  (`review-finding`) и открытые `incomplete-item` для developer;
- при retry qa, publish или verification: те же пункты без находок review;
- при retry developer work report: пункты его собственного brief, ни один из которых не принят.

Непустой список делает маршрут `fix-forward`. `tooling-retry` developer сохраняет свой маршрут и
пишет тот же список. Brief developer-retry содержит ровно эти пункты, а расхождение с
`retry_item_ids` отклоняется как нарушение инварианта.

Developer продолжает от `snapshot_commit` новыми коммитами поверх него. В completion report он
заполняет поле `carried_item_closure`, по одной записи на каждый пункт brief:
`{"item_id": <id>, "commits": [<sha>, ...]}` с коммитами цепочки retry, которые закрывают пункт, или
`{"item_id": <id>, "not_closed": "<причина>"}`. Цепочка retry состоит из этого dispatch и
предыдущих попыток, которые передали ему тот же закрытый список. Retry developer-отчёта и
`tooling-retry` developer передают следующей попытке пункты своего brief, а `snapshot_commit`
следующей попытки равен HEAD предыдущей.

Коммиты отсчитываются от `snapshot_commit` первой попытки цепочки, от которого ещё происходит
`snapshot_commit` этого dispatch. При утверждённом rebase target отсчёт идёт от него, а после ещё не
принятой попытки `rebase-fix-forward` в цепочке от её target. Поэтому пункт, закрытый предыдущей
попыткой, указывает её коммит, а после rebase его перенесённую копию.

После попытки `rebase-fix-forward` цепочке принадлежат коммиты двух видов: новые коммиты её попыток
и перенесённые копии, у которых `rebased_from` в `commit_map` отчёта попытки указывает на коммит
цепочки. Более ранний rebase тоже учитывается: копия копии ведёт к исходному коммиту. Перенесённая
копия коммита, который существовал до цепочки (лежит в `snapshot_commit` первой попытки или ниже),
отклоняется с тем же remedy, что и оригинал. Исключение одно: старый rebase stale-base не пишет
`rebased_from`, и его closure по-прежнему считает все коммиты выше target batch.

Completed-отчёт такого brief обязан содержать поле `carried_item_closure`, blocked или failed отчёт
может его содержать, а отчёты остальных brief не могут. `report submit` отклоняет с remedy
пропущенный, неизвестный или повторный пункт, пустую причину, пустой список коммитов, неразрешимый
SHA и коммит, который создала не цепочка retry. Коммиты coordinator сверяет с Git, в том числе у
brief без `commit_plan`. Пункт `not_closed` считается carried gap, и такой отчёт нечистый: политика
его сама не принимает, а `--decision accept` отклоняется. `override-warning` требует `--note`,
отличный от `none`, и записывает в решение `carried_items_gap`. `commit_map` retry-отчёта
сохраняет строгое правило сверки с планом коммитов. `batch decision-packet` показывает у пунктов
developer-retry статус `closed` с SHA коммитов или `open` с причиной.

Без утверждённого rebase target `commit_sha` retry-отчёта обязан быть потомком `snapshot_commit`.
Отчёт после amend, squash или reset отклоняется с сообщением `developer-retry candidate <sha> does
not descend from snapshot_commit <snapshot>: the retry rewrote the history it continues (amend,
squash or reset)`. Remedy: восстановить переписанные коммиты из `git reflog`, повторить исправление
новыми коммитами без amend и squash и отчитаться новым HEAD. Retry rebase-отчёта legacy-записи
stale-base (`base_rebase_required`, записанной старой версией Harness) по-прежнему проверяется от её rebase
target.

Rebase-fix-forward тоже остаётся маршрутом существующего developer-retry, а не новым переходом.
Решение `retry`, которое ведёт в `developer-retry` или `fix-forward` (retry отчёта developer,
verification, code-review, qa или publish; не `tooling-retry` и не `bypass-rerun`), делает
`git fetch` для `origin/<integration_ref>`. Маршрут становится `rebase-fix-forward` при двух
условиях:

- tip ушёл вперёд от закреплённого `integration_base_commit`;
- candidate, который продолжит retry (собственный у retry developer-отчёта, иначе последний
  принятый), ещё не содержит этот tip.

Routing record дополнительно называет `rebase_target_commit` (новый tip) и
`integration_base_commit` (база, от которой tip ушёл) и сохраняет `retry_item_ids`. `next_action`
остаётся `developer-retry`, и такой retry расходует один `retry_policy.max_developer_retries`, если
его домен отказа `code_test`. Ошибка fetch отклоняет `batch decide --decision retry` с remedy.
`decision-packet` показывает её в `route_preview.retry`. Решение только предлагает target:
`integration_base_commit` batch до accept не меняется.

Маршрут `rebase` переносит уже принятого кандидата без developer-а. Его выбирает
coordinator, когда база ушла вперёд, а исправлять нечего: accept отчёта code-review или qa без
incomplete items, или retry отчёта code-review, qa или publish с `--reason-category
candidate-change` без перенесённых пунктов и без `--retry-role developer`. Условие — роль `rebaser`
установлена и назначаема (zero-config или запись `assignment_plans.rebaser`); иначе остаётся
`rebase-fix-forward`. Routing record ставит `next_action: rebase` вместо `qa` или `publish`;
`decision-packet` показывает его заранее в `route_preview.accept` или `route_preview.retry`.
Dispatch `rebaser` переносит коммиты на `rebase_target_commit` без новых изменений и не расходует
`retry_policy.max_developer_retries`. Его отчёт обязан нести блок `rebase_check` (пары по
`patch-id`, `dropped`, `resolved_conflicts`, `generated_files` и `range_diff` при несовпавшем
`patch-id`); `report submit` пересчитывает его по Git. Принятый отчёт закрепляет цель как
`integration_base_commit` и ведёт в risk assessment, а принятое ревью прежнего кандидата покрывает
нового, поэтому дальше идёт QA без повторного code-review. Конфликт по смыслу rebaser не решает:
отчёт `blocked` уходит в developer-retry по маршруту `rebase-fix-forward`.

Target попадает в brief только через dispatch с явным approval при любой `approval_policy`, кроме
`auto` и `auto_pilot`. Approval другой политики для него отклоняется. `dispatch propose` показывает переход с полем
`rebase_target_sha`, а brief получает `rebase_target_commit`. Кроме этого brief, поле заполнено
только у developer-retry замещающего batch (см. «Замещающий batch» ниже). У остальных brief оно
равно `null`, в том числе у developer dispatch legacy-записи stale-base:

```bash
python .harness/orchestration/coordinator.py --repo . batch decision-packet --batch <batch-id>
python .harness/orchestration/coordinator.py --repo . batch decide --batch <batch-id> \
  --decision retry --reason-category code --approved-by 'имя утверждающего' \
  --approved-at <approval-time-utc>
python .harness/orchestration/coordinator.py --repo . dispatch propose \
  --batch <batch-id> --role developer --runtime claude
python .harness/orchestration/coordinator.py --repo . dispatch create \
  --batch <batch-id> --role developer --runtime claude --approved-by 'имя утверждающего' \
  --approved-at <approval-time-utc> --transition-digest <transition_digest>
```

Developer переносит коммиты над старой базой ровно на этот target
(`git rebase --onto <rebase_target_commit> $(git merge-base <snapshot_commit> <rebase_target_commit>)`),
разрешает конфликты и добавляет fix-коммиты в том же dispatch. Его `commit_map` перечисляет каждый
коммит прежнего candidate (от `git merge-base` `snapshot_commit` и target до `snapshot_commit`)
ровно один раз:

- `{"commit_sha": <копия>, "rebased_from": <оригинал>}`: перенесённая копия наследует пункт плана
  оригинала;
- `{"rebased_from": <оригинал>, "dropped": "<причина>"}`: коммит, который rebase не перенёс.

Каждый коммит после target встречается ровно один раз: как перенесённая копия или как новый коммит
`{commit_sha, plan_entry_id}` по строгому правилу retry. `changed_files` и `carried_item_closure`
считаются от target. Проверка, что candidate происходит от `snapshot_commit`, для такого brief
не действует. `report submit` отклоняет с remedy: пропущенный, повторный и неизвестный коммит прежнего
candidate, копию, совпадающую со своим оригиналом (merge target вместо rebase), пустую причину
`dropped`, коммит, который dispatch не создал, и `rebased_from`/`dropped` в отчёте brief без target.

`report submit`, `batch decision-packet` и решение `accept`/`override-warning` возвращают
`rebase_check`: `rebase_target_commit`, `previous_base_commit`, пары `rebased` с `patch_id_match`
(сравнение `git patch-id --stable`), `dropped` и `patch_id_mismatches`. Расхождение patch-id
означает конфликт, разрешённый с изменениями. Отчёт при этом не отклоняется и не теряет статус
clean, а пара показывается для delta-review. Accept такого отчёта закрепляет
`integration_base_commit` = target. Так же действует accept более позднего retry, чей candidate уже
стоит на этом target. Retry ещё не принятого rebase-отчёта, как и его `tooling-retry`, считает от
target и `changed_files`, и коммиты `carried_item_closure`. Если tip уйдёт ещё раз, review и QA
проверяют закреплённый candidate, а ветку обновляет `integration refresh` при подготовке PR.

Batch может стартовать на ветке с коммитами более раннего batch того же тикета: его
`branch_start_commit` строго потомок `integration_base_commit`. Такой batch считает свои изменения
от `branch_start_commit`. От него считаются `changed_files` и `commit_map` отчётов developer и
publish, их `scope_warnings`, checkpoint и `risk assess` (`--base-commit`, `review_scope`).
Замещающий batch считает от `integration_base_commit`. Так же считает batch, чей старт не потомок
этой базы (после принятого rebase и у resolver-batch). Brief и Context Package (`--base-commit`)
остаются на `integration_base_commit`. Правило не отличает принятые коммиты от непроверенных:
коммиты оставленного (`abandon`) batch новый batch не ревьюит.

Delta-review после fix-forward тоже не новый переход и не новое решение. Объём следующего
code-review coordinator выбирает сам в `dispatch propose` и `dispatch create --role code-review` без
`--delta-review-of`. Он делает выбор, когда выполнены все условия:

- candidate равен `commit_sha` последнего принятого developer work report batch;
- этот report относится к developer-retry;
- цепочку подряд повторённых попыток developer-retry открыл маршрут `fix-forward` или
  `rebase-fix-forward`;
- последний code-review перед цепочкой завершил отчёт на `snapshot_commit` её первой попытки и был
  принят или повторён в developer. Этот code-review называется прежним review.

Brief получает поле `delta_review_scope`: `mode` (`delta` или `full`), `route`, `prior_review`
(dispatch ID, `report_sha256`, проверенный candidate, `review_base`, `risk_assessment_id`),
`developer_dispatch_id`, `delta_base`, `delta_commits`, `reviewed_copies`, `closure`
(`carried_item_closure` принятого отчёта) и `escalations`. Transition связывает раздел полем
`delta_review_sha256`. `dispatch propose` показывает его как `delta_review_scope`. У остальных brief
поле равно `null`, в том числе при явном `--delta-review-of`: test-only delta-review работает как
раньше.

Delta вычисляется как `git diff <delta_base> <candidate_commit>`. Без rebase `delta_base` равен
candidate прежнего review, а после rebase в цепочке берутся коммиты после последнего rebase target.
Ведущие перенесённые копии считаются проверенными (`reviewed_copies`), если по парам `rebased_from`
из `rebase_check` отчётов цепочки они ведут к коммиту из диапазона прежнего review и на каждом шаге
совпадает `git patch-id`. Тогда `delta_base` равен родителю первого другого коммита. Coordinator сам
выбирает режим `full`, если найдена хотя бы одна эскалация `{reason, evidence}`:

- `new-risk-trigger`: триггер оценки риска candidate (вместе с триггерами developer) или коммитов и
  файлов delta, которого не было в оценке прежнего review;
- `file-outside-carried-items`: файл delta вне файлов перенесённых пунктов developer-retry (для
  `review-finding` это `review_scope` его review);
- `patch-id-mismatch`: пара из `patch_id_mismatches` любого отчёта цепочки;
- `dropped-commit`: запись `dropped` из `rebase_check` любого отчёта цепочки. Candidate потерял
  изменение, которое проверял прежний review, а delta оставшихся коммитов этого не показывает;
- `no-new-commits`: новых коммитов для проверки нет.

В этом случае brief описывает обычный полный review, а раздел остаётся audit evidence. В режиме
`delta` `carried_items` brief дополнительно содержит `review-finding` и `incomplete-item` для
developer из brief принятого developer-retry. Reviewer проверяет обе оси только на delta, а для
остального candidate опирается на отчёт прежнего review. Каждый пункт он учитывает в
`review.carried_items`, и пропуск, `open` или `unverified` считаются carried gap. `review_scope` и
`review.scope` остаются полными. Accept любого review, delta или полного, ведёт в `qa`, а clean-room
QA идёт на новом SHA с полными `verification_commands`. Retry delta-review передаёт следующему
developer-retry перенесённые пункты, которые review не отметил `closed`, а собственные findings
этого review получают следующие номера `review-finding-N`.

Code-review `blocker` никогда не принимается. Пока `retry_policy.max_developer_retries` ещё
допускает developer retry, для него доступны `retry` или `abandon`. Когда бюджет исчерпан, `retry`
отклоняется, а blocker закрывается через `block`, `fail` или `abandon`. Затем работу разбивают или
перепланируют в новом batch. `tooling-retry` этот бюджет не расходует и при его исчерпании не
отклоняется. Каждый такой retry по-прежнему решает человек, а серию ограничивает attention
`tooling-retry-repeated`. `--retry-role developer` на read-only стадии по-прежнему даёт
`developer-retry` с расходом бюджета.

Решение `abandon` доступно после любого completion report. Ему нужны явный approval и непустой
`--reason`. Оно переводит batch в терминальный `abandoned` и помечает незакрытые dispatch как
`abandoned`:

```bash
python .harness/orchestration/coordinator.py --repo . batch decide \
  --batch <batch-id> --decision abandon --approved-by 'имя утверждающего' \
  --approved-at <approval-time-utc> --reason 'план заменён, начинаем новый batch'
```

`abandon` не удаляет worktree, candidate, brief, report, Context Package и audit evidence, не
закрывает issue и не создаёт PR. Команда убирает только то, что не относится к evidence:
staged-копии report в agent inbox и записи QA-очереди dispatch, которые уже не запустятся. Живой QA
lease по-прежнему снимает только `qa clear-stale-lease`. Batch записывает `abandoned.last_accepted`:
последний принятый этап и его candidate. От него можно создать свежий batch на той же ветке и том
же candidate. `abandon` никогда не служит автоматическим fallback для `block`, `fail` или `retry`.
Команда `batch abandon` для batch, у которого не будет ни одного report, тоже переводит его в
`abandoned` и записывает `abandoned.last_accepted`.

### Замещающий batch: `batch create --supersedes`

Если batch закрыт решением `batch decide --decision abandon` или командой `batch abandon` после
тупика (например, blocker code-review при исчерпанном бюджете retry), работу продолжает замещающий
batch. Он создаётся для того же тикета и той же issue-ветки и начинает с `abandoned.last_accepted`.
Новый architect и ручной cherry-pick принятых коммитов не нужны:

```bash
python .harness/orchestration/coordinator.py --repo . batch create \
  --ticket '#443' --branch feature/issue-443-<slug> --worktree <тот же worktree> \
  --allowed-path '<scope>' --definition-of-done '<item>' --prohibited-change '<rule>' \
  --supersedes <abandoned-batch-id> --approved-by 'имя утверждающего' \
  --approved-at <approval-time-utc>
```

Для `--supersedes` нужно approval человека. `--approved-by` и `--approved-at` coordinator проверяет
так же, как у `batch abandon`: TTL approval и подтверждение в терминале при
`human_approval_gate: tty`. Approver с префиксом `policy:` отклоняется. Флаги approval без
`--supersedes` тоже отклоняются: обычный batch утверждается через `batch approve`. Замещающий batch
после создания тоже проходит `batch approve`.

Команда называет remedy и ничего не пишет, если:

- источника нет в текущем поколении ledger;
- его состояние не `abandoned`;
- `abandoned.last_accepted` равен `null`;
- тикет или issue-ветка отличаются;
- последний принятый candidate не разрешается в коммит.

При `null` ничего не было принято. Batch, который закрыла прежняя версия `batch abandon`, остаётся в
`failed` без `last_accepted`. В обоих случаях нужен обычный batch. Исключение: источник с `null`,
который сам замещал batch. Тогда remedy предлагает снова передать в `--supersedes` тот batch
(`supersedes.batch_id` источника), чей `last_accepted` по-прежнему последний. Abandoned batch не
держит тикет, ветку и worktree. Но другой незавершённый batch с тем же тикетом, веткой или worktree
по-прежнему блокирует создание.

Новый batch и его неизменяемый plan содержат одну и ту же неизменяемую ссылку `supersedes`:
`batch_id`, `approved_by`, `approved_at`, копию `last_accepted`, `definition_of_done_matches`,
`architect`, `start_commit` и `rebase_target_commit`. Batch, чья ссылка разошлась с plan, не
проходит проверку целостности. В `coordinator_decisions` нового batch одна запись `supersede`. Её
routing record маршрута `supersede` называет `previous_role`, `next_role`, `next_action`,
`candidate_commit` (`start_commit`), `rebase_target_commit`, `superseded_batch_id`, `rationale` и
`decided_at`.

Что переносится:

- При том же Definition of Done (списки совпадают поэлементно) переносятся принятый architect
  источника по ссылке `supersedes.architect` (`batch_id`, `dispatch_id`, `report`, `report_sha256`,
  `commit_plan_sha256`) и план коммитов, закреплённый при его accept через `--commit-plan-file`.
  Если источник сам перенёс architect, передаётся та же ссылка. Batch начинает с
  `next_action: developer`: developer dispatch создаётся сразу, а architect dispatch не допускается.
  При другом Definition of Done не переносится ничего, и стадия architect проходит заново.
- `start_commit`: candidate из `last_accepted` (`null`, если принят только architect). У
  замещающего batch без принятого developer этот candidate равен его собственному `start_commit`.
  Поэтому следующий замещающий batch в цепочке не теряет принятый candidate. Первый developer
  dispatch берёт его как `snapshot_commit`. Brief, preflight и проверка свежести Context Package
  видят один и тот же SHA. Если `start_commit` потомок integration base, закреплённой при create,
  это обычный initial developer: его `commit_map` покрывает все коммиты после base, включая
  коммиты `start_commit`.
- `rebase_target_commit`: эта base, если `start_commit` её не содержит. Тогда первый developer
  становится developer-retry маршрута rebase внутри retry. Он перебазирует коммиты на target,
  исправляет поверх и сдаёт пары `rebased_from`. `report submit` возвращает `rebase_check`. Такому
  dispatch нужно явное approval с transition digest при любой `approval_policy`, кроме
  `auto` и `auto_pilot`.
  Target остаётся в brief, пока продолжаемый snapshot его не содержит. Так бывает, например, после
  retry ещё не перебазированного отчёта.

Непринятый отчёт architect тоже можно перенести без нового architect, если человек подтвердит
именно этот отчёт:

```bash
python .harness/orchestration/coordinator.py --repo . batch create ... \
  --supersedes <abandoned-batch-id> --approved-by 'имя утверждающего' \
  --approved-at <approval-time-utc> \
  --carry-architect <architect-dispatch-id> --architect-report-sha256 <report_sha256> \
  --architect-confirmed-by 'имя подтвердившего' --architect-confirmed-at <confirmation-time-utc>
```

Подтверждение считается отдельным решением человека и привязано к байтам отчёта через
`report_sha256`. Его проверяют как approval: TTL и отдельный запрос в терминале при
`human_approval_gate: tty`. Подтверждающий с префиксом `policy:` отклоняется. Отчёт может нести
любое решение, в том числе `retry` или `reject`, или не иметь решения, если batch закрыли командой
`batch abandon` до него. Команда называет remedy и ничего не пишет, если:

- подтверждение неполное;
- флаги переноса переданы без `--supersedes`;
- dispatch не относится к architect источника или не прислал отчёт;
- outcome отчёта не `completed`;
- SHA-256 не совпадает с записанным `report_sha256`;
- Definition of Done другой;
- у источника есть `abandoned.last_accepted` (тогда работает обычный перенос);
- путь из `commit_plan` отчёта выходит за `allowed_paths` нового batch.

Ссылка `supersedes` получает `last_accepted: null`, `start_commit: null` и `supersedes.architect` с
полями `confirmed_by` и `confirmed_at`. Batch начинает с `next_action: developer` от своей base.
`commit_plan` отчёта coordinator проверяет по Definition of Done и `allowed_paths` нового batch и
закрепляет, как при accept. Поэтому замещающий batch можно спланировать с более широким scope и
сохранить отчёт architect. Недостающий путь живого batch замещения не требует: его добавляет
маршрут `scope-extension` (см. [«Расширение scope batch»](#scope-extension) ниже). Источник,
который сам перенёс подтверждённый отчёт, передаёт его дальше:
`--carry-architect` называет тот же dispatch, а ссылка указывает на batch, где лежит отчёт.

Не переносятся никогда: оценки риска, code-review, QA, carried items, регистрации candidate и
решения оператора. Они остаются evidence abandoned batch и доступны только по
`supersedes.batch_id`. Оценка риска, review и QA проходят заново на новом candidate. Запись
`supersede` не считается retry и не расходует `retry_policy.max_developer_retries`: у замещающего
batch свой бюджет. Abandoned batch только читается. Worktree должен стоять на `start_commit`. Если
тупиковая попытка оставила выше непринятые коммиты, runtime attestation отклонит developer с
remedy. Вернуть ветку назад решает человек. Coordinator ищет источник только в текущем поколении
ledger.

### Расширение scope batch: `batch extend-scope` {#scope-extension}

`batch create` замораживает `allowed_paths` в неизменяемом плане batch. Раньше, если работе
оказывался нужен файл вне scope (реестр, сгенерированная пара, тест изменяемого модуля), отчёт
отклонялся, и batch приходилось бросать через `batch abandon` и пересоздавать через
`batch create --supersedes` с повтором флагов, одобрений и стадий. Маршрут `scope-extension`
дописывает одобренные пути в тот же batch: `batch_id` сохраняется, а принятые стадии не
повторяются. `supersede` остаётся для тупика, но для недостающего пути не нужен.

**Запрос в отчёте.** Роль просит путь необязательным полем отчёта `scope_extension`:

```json
"scope_extension": {
  "paths": ["tests/payments/test_validation.py"],
  "reason": "<почему работе нужны пути>"
}
```

Поле — объект ровно с двумя ключами: `paths` — непустой список путей или glob относительно корня
репозитория без ведущего `/`, обратной косой черты и сегмента `..`, и `reason` — непустая причина.
Поле другой формы coordinator отклоняет с remedy.

- Developer, которому нужен путь вне `write_paths` brief, этот путь не пишет. Он возвращает
  `outcome: blocked` со `scope_extension` и без изменений в запрошенных путях. После расширения
  следующий dispatch получает расширенные `write_paths`.
- Architect включает в `commit_plan` путь вне `allowed_paths`, только если объявил его в
  `scope_extension`: реестр, сгенерированная пара или companion-тест идут в план и в
  `scope_extension`, а не только в `risks`. План с необъявленным путём вне scope `report submit` не
  записывает и называет пути.
- Другая write-роль (conflict-resolver, rebaser, профильный writer), которая сообщила
  `changed_files` вне `write_paths`, тоже получает отказ `report submit` с перечнем файлов. Сценарий
  восстановления: отменить эту часть коммита и сдать
  отчёт `blocked` со `scope_extension`, чтобы роль запустилась снова в расширенном scope. Изменение
  developer вне `write_paths` по-прежнему записывается как `scope_warnings` (см.
  [«Coordinator CLI и lifecycle»](run.md#4-coordinator-cli-lifecycle) в главе «Запуск и отчёты»).

**Кто одобряет расширение.** При `approval_policy: auto` расширение дописывает сама политика с
`approved_by: policy:auto`, в цепочке `report submit` или в `batch auto-decide`, если запрошенные
пути вместе с текущим scope остаются внутри write ceiling роли-writer batch. Путь за пределами
ceiling останавливает batch штатной остановкой автоматического пути, потому что ceiling в
`assignment_plans` меняет только человек. При остальных политиках расширение одобряет человек:

```bash
python .harness/orchestration/coordinator.py --repo . batch extend-scope \
  --batch <batch-id> --approved-by 'имя утверждающего' --approved-at <approval-time-utc>
```

Пути и причину команда берёт из ожидающего отчёта со `scope_extension`. Повторяемый
`--add-allowed-path <путь или glob>` добавляет пути явно, а `--reason` заменяет причину из отчёта;
без ожидающего отчёта нужны оба флага. Команда отказывает, если batch уже `completed`, `abandoned`
или `failed`, если batch спланирован до явных scope и `allowed_paths` у него нет, если все пути уже
внутри scope, если причины нет и если пути выходят за write ceiling writer. Ответ содержит
`added_paths`, действующие `allowed_paths`, число записей `scope_extensions` и `next_action`. После
расширения отчёт решается как обычно. Ручной `accept` или `override-warning` отчёта, чьё расширение
ещё не применено, coordinator отклоняет: иначе следующий dispatch
получил бы пути вне своего scope. При автоматической политике `batch auto-decide` дописывает такое
расширение сам.

**Запись и действующий scope.** `allowed_paths` batch всегда равен плану. Одобренное расширение
дописывается в список `scope_extensions` записи batch в виде `{paths, reason, approved_by,
approved_at, approver, dispatch_id, extended_at}`. `approver` равен `human` или `policy`, а
`dispatch_id` называет отчёт, который запросил расширение, или равен `null`, если пути переданы
только флагом `--add-allowed-path`. Список только растёт: хранилище runtime отклоняет замену batch,
в которой прежние записи изменены или исчезли, а `ledger validate` проверяет форму записей.

Действующий scope batch — `allowed_paths` плюс пути всех расширений по порядку. Его получают
`write_paths` и `allowed_paths` следующего brief, transition dispatch, проверка плана architect и
гейт плана под `approval_policy: auto`. Профиль проверки по-прежнему выбирается по замороженному
`allowed_paths`. Dispatch, созданный до расширения, хранит scope момента создания, и проверка
целостности его принимает. Audit-запись замены batch несёт решение `scope-extension` с одобрившим,
путями и причиной, поэтому история batch показывает исходный scope плана и каждое расширение.

Чаще всего batch расширяют тестом изменяемого модуля. Такие тесты заранее называет поле
`scope_hints` в ответе `batch preflight` (см. [«Бюджет контекста и preflight»](setup.md#preflight)).

### Поле `route`: routing record, decision packet и audit

Каждое решение `retry` и `abandon` в `batch decide` записывает выбранный маршрут восстановления в
`routing.route`. Это одно значение закрытого набора: `developer-retry`,
`same-candidate-rerun` (новый code-review, qa или publish на том же SHA), `verification`,
`architect-retry` и `abandon`. Остальные значения `batch decide` записывает только при особых
условиях или не записывает вовсе:

- `report-completion` `batch decide` не записывает. Его называет `completion` в ответе
  `report submit`, когда цепочка политики после записанного report остановилась (см.
  [«Coordinator CLI и lifecycle»](run.md#4-coordinator-cli-lifecycle) и
  [«Занятый ledger»](operations.md#ledger-report-complete-ledger-release-lock)).
- `carry-over` записывают `accept` или `override-warning` с `--findings-file` и `batch carry-over`
  (см. [«Coordinator CLI и lifecycle»](run.md#4-coordinator-cli-lifecycle)). Это routing record с
  `previous_role: developer`, `next_role` и `next_action` `code-review`, `candidate_commit`,
  `carried_item_ids` и `rationale`, без `reason_category` и `decided_at`. К `next_action` он не
  применяется: следующий шаг идёт через оценку риска, как при любом accept developer. Тот же
  маршрут записывает `accept` или `override-warning` read-only отчёта с `--carry-incomplete` (см.
  [«Coordinator CLI и lifecycle»](run.md#4-coordinator-cli-lifecycle)). Тогда `previous_role` равна стадии отчёта, а
  `next_role` и `next_action` задают обычный следующий шаг её accept.
- `tooling-retry` записывает `retry` с категорией `tooling` (см. выше), а также `retry --narrowed`,
  если пункт содержит `tooling_blocker`.
- `bypass-rerun` записывает `retry` с категорией `block-bypass` (см. выше).
- `narrowed-retry` записывает `retry --narrowed` по невыполненным пунктам read-only отчёта (см.
  [«Coordinator CLI и lifecycle»](run.md#4-coordinator-cli-lifecycle)). Его routing record дополнительно называет
  `carried_item_ids`.
- `fix-forward` записывает `retry`, который ведёт в `developer-retry` с непустым закрытым списком
  перенесённых пунктов (см. выше).
- `rebase-fix-forward` записывает `retry`, который ведёт в `developer-retry`, пока integration base
  ушла вперёд (см. выше). Его routing record дополнительно называет `rebase_target_commit` и
  `integration_base_commit`.
- `rebase` записывает accept отчёта code-review или qa либо retry с `candidate-change`, пока
  integration base ушла вперёд и исправлять нечего (см. выше); routing record называет
  `rebase_target_commit`, `integration_base_commit` и `candidate_commit`.
- `supersede` `batch decide` не записывает: его записывает `batch create --supersedes` в
  `coordinator_decisions` нового batch (см. «Замещающий batch» выше).
- `environmental-restart` и `rewind` `batch decide` не записывает. `batch resume-stop` записывает
  `environmental-restart`, если перезапускает исходный dispatch, иначе `rewind`. `batch rewind`
  записывает `rewind`. Routing record содержит `candidate_commit` и `recovery_event_sha256` (см.
  [«Восстановление»](recovery.md#_8)).
- `accept-conditional` записывает `batch decide --decision accept-conditional`. Routing record
  содержит `stage` и `candidate_commit` (см. [«Восстановление»](recovery.md#_8)).
- `scope-extension` `batch decide` не записывает как маршрут retry. Его решение записывают
  `batch extend-scope` и политика `auto` в audit-запись замены batch, а сам batch получает запись
  в `scope_extensions` (см. [«Расширение scope batch»](#scope-extension) выше).

Каждый routing record с `next_action: developer-retry` (`developer-retry`, `fix-forward`,
`rebase-fix-forward` и `tooling-retry` developer) дополнительно называет `retry_item_ids`. Маршрут
ставится там же, где `next_action`, по тем же структурированным данным и никогда по свободному
тексту. У `abandon` routing record той же формы, но `reason_category`, `next_role`, `next_action` и
`candidate_commit` равны `null`, а `rationale` содержит только структурные факты (`--reason`
остаётся в `note`). Нормативная таблица «ситуация → маршрут → кто утверждает → evidence» находится
в разделе «Recovery route table» файла `.harness/orchestration/playbook.md`.

`batch decision-packet` показывает маршрут до записи решения. Поле `route_preview` содержит
`retry` (routing record, вычисленный так же, как в `batch decide`, но без `decided_at`) и `abandon`
(`{"route": "abandon"}`). Packet принимает те же `--reason-category`, `--retry-role developer` и
`--narrowed`, что и `batch decide`, и ничего не пишет. Для уже решённого report и для пакета
следующего dispatch `route_preview` равен `null`:

```bash
python .harness/orchestration/coordinator.py --repo . batch decision-packet \
  --batch <batch-id> --reason-category verification-infrastructure
```

Preview не проверяет `retry_policy.max_developer_retries`. При исчерпанном бюджете он по-прежнему
показывает маршрут `developer-retry`, `fix-forward` или `rebase-fix-forward`, а
`batch decide --decision retry` такое решение отклоняет. Как и `batch decide`, preview делает fetch
`origin/<integration_ref>` и поэтому показывает предложенный `rebase_target_commit`. Если маршрут
retry вычислить нельзя (например, упало настроенное расширение retry reason classifier), packet всё
равно строится. Тогда `route_preview.retry` равен `{"route": null, "refused": ..., "remedy": ...}`
с той ошибкой, которой откажет `batch decide --decision retry`.

С `--findings-file <path>` packet добавляет `route_preview["carry-over"]`. Это запись, которую
сделает `batch decide --findings-file` на ожидающем developer report, а без такого report
`batch carry-over`. Если записи не будет, там лежит отказ той же формы
`{"route": null, "refused": ..., "remedy": ...}`. Без флага `route_preview` не меняется.

Каждое решение `batch decide` хранит в transition audit record batch деталь `decision`:

- `dispatch_id`;
- `decision`;
- `route`: `carry-over` у `accept` и `override-warning` с `--findings-file` или
  `--carry-incomplete`, `null` у решения без маршрута (остальные `accept`, `override-warning`,
  `block`, `fail`);
- `evidence`: `dispatch_id`, путь `report` и `report_sha256` неизменяемого report;
- `approver`: `{"kind": "policy", "name": "low_risk" | "milestone" | "auto" | "infrastructure-retry"}`
  для решения по политике или `{"kind": "human", "name": <--approved-by>}` для явного решения;
- `approved_at`.

Решение `batch carry-over` пишет ту же деталь с `route: "carry-over"` и
`{"kind": "policy", "name": "carry-over"}`. `batch create --supersedes` пишет деталь с
`"dispatch_id": null`, `decision` и `route` `supersede`, ссылкой на abandoned batch в `evidence`
(`batch_id`, `last_accepted`, `architect`) и `{"kind": "human", ...}`. Вид approver определяет путь,
которым решение утверждено, а не строка имени. Деталь входит в ту же audit-запись и ту же
контрольную сумму, что и переход batch. Маршрут вне закрытого набора coordinator отклоняет с
remedy при записи и при чтении batch.

## Автоматический путь `approval_policy: auto` {#approval_policy-auto}

Автоматическую политику задаёт [`approval_policy`](../../getting-started/settings/orchestration/policies.md): `auto` или `auto_pilot`. Она действует, пока
конфигурация проекта и план batch выбирают одно и то же значение и batch не остановлен. Этот раздел
относится к обоим значениям; отличия `auto_pilot` описаны в разделе [Autopilot](#autopilot). Сессия не передаёт `--approved-by` и `--approved-at`. Политика согласует:

- `batch approve`: `coordinator_approval.approved_by` равен `policy:auto`;
- `dispatch create`, включая вехи `publish`, `risk-trigger`, `risk-reassessment-required`,
  `bypass-rerun`, `rebase-fix-forward`, `rebase-target` и `rebase`;
- `dispatch resume --trigger` для планового продолжения, кроме `human-decision`;
- `batch carry-over`: решение пишется как `policy:auto`, а не `policy:carry-over`;
- расширение scope из поля отчёта `scope_extension`, если пути остаются внутри write ceiling
  writer (см. [«Расширение scope batch»](#scope-extension)).

Явный `--approved-by` при автоматической политике остаётся approval человека. Каждое согласование политики
записывается одной хешируемой записью в `batch.auto_decisions` (`sequence`, `kind`, `dispatch_id`,
`approved_by`, `approved_at`, `rationale`, `evidence`). Валидация ledger пересчитывает
`record_sha256` и сверяет запись с согласованием, которое она называет.

Чистый отчёт по-прежнему принимает цепочка `report submit` или `qa run`. Для остальных отчётов,
включая отчёт publish, сессия запускает:

```bash
python .harness/orchestration/coordinator.py --repo . batch auto-decide --batch <batch-id>
```

Команда вычисляет решение из фактов ledger, проводит его через проверки `batch decide` и пишет как
`policy:auto` с маршрутом, причиной и evidence. Сессия передаёт только входы, которые требуют
суждения:

- `--commit-plan-file`: план architect, если в отчёте нет поля `commit_plan`. План из отчёта
  политика закрепляет без файла. Политика закрепляет план, если он лежит внутри `allowed_paths` и
  покрывает все пункты DoD. Иначе, а также при расхождении файла и плана из отчёта, путь
  останавливается. Если команда не может прочитать файл как JSON-объект, она отказывает и ничего
  не пишет.
- `--findings-file`: находки coordinator для принятого отчёта developer.
- `--bug-ticket`: bug-тикет на инструмент для `tooling-retry`. Без него команда отказывает и
  ничего не пишет.
- `--block-bypass --note`: роль обошла блокировку hook или инструмента.

Политика принимает чистый отчёт и записывает его риски как `accepted_risks`. Отчёт review, в
котором ось Standards или Spec называет `blockers`, не считается чистым. Для остальных отчётов
политика выбирает `retry` по `route_preview`. Политика никогда не выбирает `override-warning`,
`block`, `fail` или `abandon`. Отчёт conflict-resolver в автоматический путь не входит: его решает
человек.

Закрытый список остановок:

| `category` | `reason` |
| --- | --- |
| `integrity-failure` | `runtime-unavailable`, `stale`, `model-mismatch`, `worktree-mismatch`, `harness-snapshot-changed`, `deterministic-gate-failed`, `ledger-validation-failed`, `operational-hold` |
| `budget-exhausted` | `retry_policy.max_developer_retries`, `continuation_policy.max_continuations`, `continuation_policy.max_rate_limit_resumes`, `attention_policy.max_infrastructure_retries`, `tooling-retry-repeated`, `narrowed-retry-repeated`, `review-retry-repeated` |
| `no-automatic-route` | `unknown-reason`, `abandon-dead-end`, `supersede-dead-end`, `qa-environment-failure`, `carried-items-not-closed`, `verification-plan-failure`, `review-late-findings` |

`batch auto-decide` и `batch auto-report` ищут остановку в таком порядке: целостность, бюджет,
маршрут. Coordinator пишет остановку один раз в `batch.auto_stop` вместе с итоговым отчётом.
`runtime-unavailable` означает, что runtime упал после запуска worker или отказал до его старта.
`ledger-validation-failed` команда только выводит: ledger недостоверен. Остановку `operational-hold`
политика записывает, когда runtime store удерживает batch. Отчёт она тогда не решает и abandon не
делает, а удержание снимает только `recovery resume` (раздел
[«Удержание batch и команды `recovery`»](recovery.md#batch-recovery)). Остановка не создаёт решения
и не ослабляет валидацию. После остановки каждый шаг batch требует `--approved-by`. Вернуть
batch на автоматический путь может только человек: `batch resume-stop --resume-auto` или
`batch rewind --resume-auto` действуют до следующей остановки, если конфигурация и план batch
по-прежнему выбирают автоматическую политику. Без этого флага batch остаётся на ручном согласовании.

Остановку `no-automatic-route`/`unknown-reason` политика записывает и при недоказанном
отказе read-only стадии или publish (см. «Домены отказа»). Решение тогда не
записывается, а evidence остановки сохраняет `failure`. Ту же остановку с `sign: read-only-check`
политика записывает вместо `retry`, когда отчёт code-review не содержит находок и его единственное
препятствие — непройденная проверка (`fail` или `not_run`): дефект diff не доказан, поэтому повтор
разработчика ничего не исправит и не должен тратить `retry_policy.max_developer_retries`. Evidence
перечисляет такие проверки, а человек читает их свидетельство: если причина в окружении (toolchain,
инструмент, тайм-аут), он исправляет окружение и повторяет review, а если причина в diff, называет её
через `batch decide --decision retry --reason-category code`.

Остановку `no-automatic-route`/`carried-items-not-closed` политика записывает вместо `retry`, когда
единственное препятствие отчёта разработчика — переносимые пункты, которые он отметил `not_closed` с
причиной. Повтор такой пункт не закроет и только потратит бюджет, поэтому evidence перечисляет пункты
и причины, а человек решает `override-warning` с заметкой или `retry`. Developer-retry, который
только отмечает пункты `not_closed` и не делает коммитов, отправляет пустой `commit_map`. Провал
проверки эту остановку не перекрывает, если каждая непройденная проверка — стадия `verification_plan`,
которая провалилась и при предыдущем запуске.

Остановку `budget-exhausted`/`narrowed-retry-repeated` политика записывает вместо третьего
`narrowed-retry` подряд. Условие: отчёт пришёл из narrowed-retry отчёта, который сам пришёл из
narrowed-retry, на том же кандидате, и повторяет его собственные незакрытые пункты и непройденные
проверки с тем же свидетельством (с точностью до пробелов и порядка). Первый narrowed-retry не
останавливается: он прогоняет меньше пунктов, чем полный запуск, и может их закрыть. Evidence
остановки называет `previous_dispatch_id`, `candidate_commit`, повторившиеся `incomplete_items` и
`checks`. Человек устраняет причину, которую называет свидетельство (лимит инструмента или
окружения), и решает `batch decide --decision retry --narrowed`, либо завершает стадию через
`batch decide --decision block` или `batch abandon`.

Остановку `budget-exhausted`/`review-retry-repeated` политика записывает вместо третьего `fix-forward`
подряд после code-review. Условие: маршрут ожидающего отчёта code-review — `fix-forward`, и два
предыдущих code-review активной цепочки политика тоже отправила в `fix-forward`. Каждый review
находит новый дефект, поэтому ещё один fix-forward может не сойтись и только потратит
`retry_policy.max_developer_retries`. Отчёты разработчика между review цепочку не прерывают, а иное
решение по code-review, решение человека или отчёт архитектора прерывают. Evidence перечисляет
`reviews` — `dispatch_id`, `candidate_commit` и `findings` каждого review от старого к новому,
ожидающий review последним. Человек читает историю находок: если находки повторяют остаточный риск,
принятый архитектором, или требуют пересмотра дизайна, он возвращает batch через
`batch rewind --to architect`; если оставшийся риск приемлем, решает
`batch decide --decision override-warning`; иначе разрешает ещё один fix-forward через
`batch decide --decision retry`.

Остановку `no-automatic-route`/`review-late-findings` политика записывает вместо `fix-forward`, когда
delta-review сообщает только поздние находки. Условие: бриф review ограничен дельтой исправления
(`delta_review_scope.mode: delta`), единственные препятствия отчёта — его находки, и каждая находка не
ниже `auto_retry_min_severity` ссылается на `путь:строка` (или `путь:первая-последняя`), но ни одна
ссылка не попадает в строки, которые изменил `git diff -U0 <delta_base> <candidate_commit>`. Такая
находка относится к коду, который уже судил прежний review, а не к регрессии исправления, поэтому
повтор разработчика не должен тратить бюджет без решения человека. Находка без ссылки или со ссылкой на
изменённую строку оставляет `fix-forward`. Evidence называет `candidate_commit`, `delta_base`,
`delta_commits`, `changed_lines` и поздние `findings`. Человек решает
`batch decide --decision retry`, чтобы исправить их (это тратит developer retry),
`batch decide --decision override-warning`, чтобы принять риск, или возвращает batch через
`batch rewind --to architect`.

Остановку `no-automatic-route`/`verification-plan-failure` политика записывает вместо `retry`, когда
провал стадии `verification_plan` повтор разработчика не исправит. Признак `sign: configuration`
означает, что стадия `pytest` завершилась с кодом 4: это ошибка использования до запуска тестов,
например тестовый путь, который скрипт стадии не принимает. `batch create` заморозил стадию в батче,
поэтому человек исправляет `verification_plan_policy` или скрипт стадии и перепланирует батч через
`batch abandon` и `batch create --supersedes`. Evidence остановки с `sign: configuration` несёт
`fmea` записи `verification-plan-path-rejected`. Если стадия ticket-diff получила тестовый модуль
другого runner (e2e-набор, собственные тесты инструмента вне корней pytest), задайте
`tool.pytest.ini_options.testpaths` в `pyproject.toml` ветки тикета или перенесите тест под эти
корни и закоммитьте правку. Следующий developer dispatch перестроит план ticket-diff и оставит
такие тесты вне стадии. Признак `sign: repeated` означает, что стадия
провалилась с тем же evidence, что и при предыдущем запуске; evidence остановки называет
`previous_dispatch_id`. Ни один признак не тратит `retry_policy.max_developer_retries`.

Coordinator пишет итоговый отчёт один раз в `batch.auto_report`: при accept отчёта publish или при
остановке. Отчёт перечисляет решения `policy:auto`, принятые риски, findings, retry и потраченный
бюджет, покрытие DoD по плану коммитов, результаты review и QA и остановку. Вывести отчёт:

```bash
python .harness/orchestration/coordinator.py --repo . batch auto-report --batch <batch-id>
```

Если отчёт ещё не записан, команда записывает остановку, которую показывает ledger, или выводит
живой отчёт с `recorded: false`. `batch auto-decide` не открывает и не мержит PR. При `auto` PR
открывается только после явного подтверждения человека. При `auto_pilot` PR открывает и мержит
процесс Autopilot, но слияние в базовую ветку всегда остаётся за человеком.

## Autopilot: очередь тикетов эпика {#autopilot}

Autopilot проводит очередь тикетов одного эпика до финального PR. Он работает внутри процесса
`harness-runtime serve`: берёт тикеты в порядке зависимостей, находит их PR или запускает команду,
которая их создаёт, сливает эти PR в `integration/*` и открывает PR из `integration/*` в базовую ветку.
Финальный PR сливает человек. Запуск начинает только команда `pilot start` или скилл
[`/pilot`](../../skills/pilot.md), который сам собирает очередь тикетов.

### Включить Autopilot {#autopilot-enable}

1. В `.harness/orchestration.json` задайте `approval_policy: "auto_pilot"`. Вместе с ним обязательны
   `human_approval_gate: "trusted"` и `worker_attestation_required: true`.
2. Настройте [`autopilot_policy`](../../getting-started/settings/orchestration/policies.md#autopilot):
   профиль `dev`, `stage` или `prod`, допустимые риск-триггеры и действие при провале тикета.
3. Запустите `harness-runtime serve --repo .` сами: в отдельном терминале или как
   [сервис](setup.md#runtime). Процесс, который поднял hook
   [автозапуска](operations.md#runtime-autostart), не подходит: он останавливается, когда ход сессии
   завершён, и обрывает запуск Autopilot. Перезапускать `serve` после правки политики не нужно:
   `pilot start` каждый раз читает `.harness/orchestration.json` заново.
4. Установите и авторизуйте `gh` в окружении этого процесса: Autopilot работает с PR только на GitHub.
   Создайте в репозитории метку `pr::integration`, без неё `gh` не откроет финальный PR.

Список `auto_accept_risk_triggers` действует, когда `report submit` или `qa run` сам принимает чистый
отчёт. Отчёт с триггером вне списка остаётся без решения. То же происходит, если триггер запрещает
профиль: `dev` не запрещает ничего, `stage` запрещает `authorization-security`, `prod` — ещё
`data-migration`, `schema-change` и `transactions`. Решение человека при этом не требуется:
`batch auto-decide` принимает такой чистый отчёт, как и при `auto`, и записывает триггеры в
`accepted_risks`.

### Запустить эпик {#autopilot-start}

Опишите очередь в JSON-файле. Без `--tickets-file` очередь пуста.

```json
[
  {"ticket_id": "101", "branch": "feature/issue-101-schema"},
  {"ticket_id": "102", "branch": "feature/issue-102-api", "depends_on": ["101"]}
]
```

`ticket_id` и `branch` обязательны. `depends_on` задаёт только порядок: если тикет провалился, а
действие при провале — `defer` или `skip`, зависящие от него тикеты всё равно выполняются.
ID содержит от 1 до 64 символов: латинские буквы, цифры, `.`, `_`, `-`, первым стоит буква или
цифра. Символ `#` не допускается. Неизвестная зависимость или цикл останавливают запуск.

```bash
python .harness/orchestration/coordinator.py --repo . pilot start \
  --epic 100 --integration-branch integration/payments --tickets-file queue.json
python .harness/orchestration/coordinator.py --repo . pilot status
python .harness/orchestration/coordinator.py --repo . pilot stop
```

- `--base-branch` задаёт цель финального PR. По умолчанию это `base_branch` из
  `.harness/project.json`, а если его нет — `master`.
- `--worker-command` задаёт команду для тикета, у которого ещё нет открытого PR. Программа — только
  `claude`, `codex` или `harness`. Autopilot дописывает к команде ID тикета, его ветку и ветку
  интеграции. Команда ограничена 300 секундами, а `pilot stop` её отменяет.

В репозитории одновременно идёт один запуск Autopilot. Второй `pilot start` получает отказ.

### Что делает запуск {#autopilot-run}

1. Autopilot берёт тикеты по одному в порядке зависимостей.
2. Для тикета он ищет открытый PR (не draft) из ветки тикета в `integration/*`. Если PR нет, он
   запускает `--worker-command` и ищет снова. Если команда завершилась с ошибкой или PR так и нет,
   тикет считается проваленным.
3. Autopilot сливает PR тикета в `integration/*` методом squash, если HEAD SHA не изменился с момента,
   когда он нашёл PR. Иначе PR попадает в `skipped_prs` и остаётся открытым.
4. После очереди он проверяет PR, которые остались открытыми в `integration/*`. `CHANGES_REQUESTED` или
   упавший CI завершает запуск без финального PR. Незавершённые проверки тоже завершают запуск без
   него: дождитесь их и повторите `pilot start`.
5. Если препятствий нет, Autopilot открывает финальный PR с меткой `pr::integration` и ждёт человека
   (`awaiting_human_merge`).

!!! warning "Autopilot не проверяет CI и ревью перед слиянием PR тикета"
    Проверки и ревью он смотрит только после очереди и только у открытых PR. Если они должны блокировать
    слияние, включите на GitHub защиту веток `integration/*`.

Провал тикета обрабатывает поле `on_ticket_failure`: `stop` останавливает запуск, `defer` и `skip`
переходят к следующему тикету. Профили `stage` и `prod` выполняют `skip` как `stop`. Ошибка `gh`,
тайм-аут команды или отказ GitHub слить PR обрывают запуск при любом значении поля.

Финальный PR может не содержать проваленный или пропущенный тикет, поэтому сверьте `merged_prs` с
очередью. Перед повторным `pilot start` уберите слитые тикеты из очереди и из `depends_on`: открытого PR
у них уже нет, и Autopilot сочтёт их проваленными.

### Проверить состояние {#autopilot-status}

`pilot status` показывает, идёт ли запуск (`running`), какой запуск начат последним (`active`), отчёт
последнего завершённого запуска (`last_report`) и ошибку, которая оборвала запуск (`last_error`). После
такой ошибки `last_report` остаётся от прежнего запуска, поэтому сверьте `saga_id`. В отчёте смотрите:

| Поле | Что показывает |
| --- | --- |
| `state` | `awaiting_human_merge` — финальный PR открыт; `stopped` — запуск остановлен; `idle` — запуск закончился без финального PR из-за ревью или CI |
| `merged_prs`, `skipped_prs` | слитые и пропущенные PR тикетов |
| `final_pr` | финальный PR, который ждёт человека |
| `stop_reason`, `breaker` | почему запуск остановился |
| `saga_id` | ID для `saga status` и фильтра во вкладке «Логи» |

Статус хранится в памяти процесса и пропадает после его перезапуска. Шаги запуска остаются в
[Saga](recovery.md#saga).

## Approval, привязанный к digest перехода {#approval-digest}

`dispatch propose` принимает те же аргументы, что и `dispatch create`, но brief не пишет. Он
регистрирует общий Context Package, который закрепит brief, и возвращает канонический переход и его
`transition_digest`. Это SHA-256 от batch ID, ID и роли предыдущего dispatch, reason category,
следующей роли и действия, purpose, candidate SHA, base SHA, review scope, verification commands,
Context Package ID и required gates. `dispatch create` с явным approval обязан получить этот digest
в `--transition-digest`. Coordinator пересчитывает переход из ledger и отклоняет любое расхождение.
Поэтому при изменении scope, candidate, роли, verification command, reason category или Context
Package нужны новый `propose` и новое approval. Coordinator сохраняет digest в approval и в
неизменяемом brief вместе с самим переходом, а валидация ledger его пересчитывает. Approval
политики (`milestone`, `low_risk`) выводится из создаваемого перехода и привязан к его собственному
digest. При `human_approval_gate: "tty"` запрос подтверждения показывает digest.

Если Repo Map закрепляемого пакета имеет tier не `full`, результат `dispatch propose` дополнительно
содержит `context_package_quality_warning`: tier, причину деградации и parser provenance. Это
предупреждение для утверждающего человека, а не блокировка dispatch. Для `full` поля нет.

Без `repo_map_policy.min_tier` и `min_tier_by_role` деградация Repo Map никогда не блокирует
dispatch: остаётся только необязывающее предупреждение. `repo_map_policy` может содержать
`min_tier` (общий минимум для репозитория) и `min_tier_by_role` (переопределение по роли, ключи
только `architect`, `developer`, `code-review`, `review-standards`, `review-spec`, `review-unslop`). Тогда порядок такой: override роли, затем
`min_tier`, затем отсутствие gate. Если для роли задан минимум, а tier закреплённого Context Package
ниже требуемого (порядок уровней: `minimal` < `full`), coordinator отклоняет и
`dispatch propose`, и `dispatch create` ещё до approval. Причина называет роль, фактический и
требуемый tier. Проверка выполняется в общем пути до ветвления на `propose` и `create`, поэтому
готовый `--transition-digest` её не обходит. Роль, которой нет в `min_tier_by_role`, без общего
`min_tier` работает по умолчанию, без блокировки.

Просроченное (`approval_ttl_seconds`) или отклонённое в терминале approval даёт отказ
(fail-closed): coordinator не повторяет вызов сам и не подставляет более старое approval.

## Idempotency read-only retry {#idempotency-read-only-retry}

Brief ролей `architect`, `code-review`, `qa` и publish хранит
`retry_idempotency_key = sha256(role + candidate SHA + base SHA + review scope + reason category +
digest verification commands)`. Пока в открытом batch есть активный (не решённый, не отменённый, не
abandoned) dispatch с тем же ключом, новый dispatch отклоняется. Завершённый retry не мешает новому
dispatch на том же candidate: тот получает новый неизменяемый ID. Смена candidate всегда меняет
ключ. Повторный review или QA никогда не правит прежние report и brief.

## Context pressure {#context-pressure}

`dispatch context-pressure --dispatch <id> --observed-tokens <N> --source probe|provider-usage|
runtime-adapter` пишет наблюдение: `observed_tokens`, `context_limit`, `warning_threshold`, `level`
(`ok`/`warning`/`critical`) и `recorded_at`. Без `--observed-tokens` число берёт настроенный
`context_telemetry_provider`. Источником может быть только провайдер или runtime: self-report модели
отклоняется. Лимит и доля предупреждения берутся из brief. Запись только фиксирует наблюдение: она
не меняет `next_action`, не создаёт retry и не снимает approval.

При `critical` запись сообщает worker его обязанность. Write-роль создаёт checkpoint на ближайшей
зелёной границе TDD или возвращает structured blocker. Read-only роль возвращает blocker.
Continuation создаётся только из checkpoint и только с новым model self-report. Для категории retry
`context-pressure` нужна такая запись уровня `critical` для отчитавшегося dispatch.

## Attention state {#attention-state}

`needs_attention` служит флагом batch, а не состоянием lifecycle. Он не меняет `state`,
`next_action`, candidate и evidence, но запрещает создавать следующий dispatch. Флаг описывают поля
`needs_attention`, `attention_reason`, `attention_since`, `last_safe_action` и
`recommended_human_action`. Причины:

| `attention_reason` | Когда |
| --- | --- |
| `operational-hold` | runtime store удерживает batch записью `recovery/hold/<batch_id>.json`; после устранения причины человек снимает attention, затем `recovery resume` снимает удержание |
| `unknown-reason` | retry с причиной `unknown` |
| `infrastructure-retry-repeated` | operational retry одного candidate больше `max_infrastructure_retries` |
| `tooling-retry-repeated` | третий подряд `tooling-retry` на одном candidate; снимается после исправления инструмента |
| `retry-queued-too-long` | принятый retry ждёт dispatch дольше `retry_queue_seconds` |
| `stale-evidence` | Context Package, закреплённый в незавершённом dispatch, расходится с base или текущим developer candidate (тем же, что выбирает `snapshot_commit`) |
| `stale-dispatch` | живой dispatch молчит дольше `stale_dispatch_seconds` |

Флаг ставят `batch decide --decision retry`, `dispatch wait` (событие `stale`) и
`batch attention check --batch <id>`. Последняя команда только оценивает текущее состояние batch.
Снимает флаг только человек. Команда
`batch attention resolve --batch <id> --note '…' --approved-by … --approved-at …` подтверждает открытые findings (то же событие повторно не поднимается) и пишет
событие в `attention_events`. Если настроен `human_notifier`, coordinator вызывает его, когда ставит
флаг. Сбой адаптера записывается как `failed` и флаг не отменяет.

## Смотрите также {#see-also}

- [Политики](../../getting-started/settings/orchestration/policies.md): поля `approval_policy`, `autopilot_policy` и бюджеты повторов.
- [Восстановление](recovery.md): как снять удержание batch, повторить этап и прочитать Saga.
- [Чистый QA](qa.md): откуда берётся решение по отчёту QA.
- [Code review](../code-review.md): какие findings возвращают работу разработчику.
- [Остановка и RCA](../../concepts/error-stops.md): как читать причину и remedy отказа.
- [Публикация и PR](publish.md): что происходит после решения `completed`.
