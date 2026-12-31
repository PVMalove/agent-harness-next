# Implement: реализация

## 1. Название и локализация

- **Английское название:** `Implement`
- **Русский перевод:**

```text
Реализация
```

## 2. Полный перевод текста скила

Ядро навыка лежит в `SKILL.md`, а процедуры по условию — в `references/`: рантайм Claude Code
(`claude-code-runtime.md`), тест-автор полного маршрута (`test-author.md`), [worktree](../concepts/worktrees.md) задачи
(`issue-worktree.md`), план коммитов
(`commit-plan.md`), автоматический путь (`auto-path.md`), остановки и восстановление (`recovery.md`),
ожидание и наблюдение воркеров (`workers.md`). Ниже перевод всего текста. Порядок разделов
совпадает с `SKILL.md`, кроме одного: «Контракт coordinator» стоит после «Подготовки batch», а в
`SKILL.md` — перед ней.

<div class="ah-skill-text" markdown="1">

```yaml
name: implement
description: Проводит один afk-тикет с меткой pipeline::full через dispatch архитектора, разработчика, code-review, QA и publish и предлагает /to-pull-requests. Вызывается явно, когда установлена capability backend-orchestration; для pipeline::fast — /fast-implement, для hitl — /to-guide. Сам код фичи не пишет.
disable-model-invocation: true
```

### Реализация

**Цель:** провести ровно один тикет через `architect → developer → code-review → qa → publish` или через
стадии flow, выбранного для тикета («Подготовка batch» → «Выбор flow»), затем предложить
[`/to-pull-requests`](to-pull-requests.md). Эта сессия **и есть** coordinator: она создаёт dispatch и наблюдает за ними, но
сама тикет не реализует.

Языковой контракт: агенты общаются между собой и пишут свободный текст протокола и доказательств
состояния по-английски. Каждый completion report для этого coordinator пишется по-русски и содержит
`"report_language": "ru"`; команды, пути, ID и цитаты доказательств остаются дословными. Значения,
которые читает машина, остаются точными английскими enum: `outcome: completed | blocked | failed`,
`result: pass | fail | not_run` у проверки и `blockers.status` / `risks.status: none | present`.
Каждое поле blockers/risks это объект status/details; переводится только описание. Правило касается
и текста, который пишет сама сессия: переведите тикет на английский, прежде чем он попадёт в batch
или промпт воркера. `definition_of_done` и `prohibited_changes` с кириллицей отклоняются сразу.
Промпт воркера с непереведённым текстом тикета нарушает тот же контракт, но coordinator этого не
видит.

#### Маршрут

Это opt-in маршрут [`backend-orchestration`](../backend-orchestration.md). Проверьте, что установленный coordinator работает:

```bash
python .harness/orchestration/coordinator.py --repo . dispatch status
```

Если команда недоступна или не читает своё состояние, остановитесь. Для тикета [`pipeline::fast`](../reference/labels.md)
предложите [`/fast-implement`](fast-implement.md). Для тикета `pipeline::full` объясните, что маршруту нужна capability
`backend-orchestration`, или что разработчик может сменить метку на `pipeline::fast` в трекере и
запустить `/fast-implement`. Ответ `ledger_busy` не означает недоступность: блокировку ledger держит другая
операция coordinator, поэтому повторите команду через `retry_after_seconds`. Не выводите и не чините
opt-in capability сами. Доведите один тикет до конечного состояния batch, прежде чем браться за
следующий. Единственное исключение — [остановка](#error-stops).

До записи в трекер убедитесь, что сессия открыта в основном checkout. Для существующего
worktree задачи примените процедуру своего runtime (в Claude Code — `EnterWorktree` с
`path=<issue-worktree>`, затем `ExitWorktree` с `action: keep`, без команд координатора между
ними) и выполните `worktree check --worktree <issue-worktree>` внутри песочницы сессии.
Продолжайте после `"writable": true`. Если команда
отказала, укажите путь из ошибки и способ подготовить сессию. Для нового worktree проверьте,
что `runtime status` перечисляет `worktree.create` или сессия может писать в `.git/worktrees`.
До смены статуса тикета проверьте запись в каталог отчётов. Проверьте запись в новый checkout перед
созданием batch. [Право записи сессии](#issue-worktree)

Если другой batch держит тот же незавершённый тикет, ветку или worktree либо исчерпан
`concurrency_budget`, проверьте `batch list --open`, конфликтующий dispatch и его decision packet.
Сообщите разработчику, какой batch блокирует работу и как завершить его штатно. Если его воркер
больше не может прислать report, сначала запустите `batch auto-report`, [`batch decision-packet`](../guides/orchestration/decisions.md),
`dispatch status` и `ledger validate` и процитируйте оценку `startup` этого dispatch: состояние
воркера, классификацию сбоя и то, что осталось неизвестным. Объясните, какой вариант подходит:
ожидание, исправление запуска, одобренный человеком [`batch resume-stop`](../guides/orchestration/recovery.md), `batch rewind` или отмена
неотправленного dispatch. Объясните, почему не подходят остальные. Только после этого предложите
`batch abandon` как отдельное явное решение человека обо всём batch. Покажите готовую к копированию
команду с фактическим ID batch, проверенным именем оператора,
`--approved-at "$(date -u +%Y-%m-%dT%H:%M:%SZ)"` и причиной, которая опирается на наблюдаемый сбой.
Не подставляйте `--approved-by` так, будто оператор уже одобрил действие, и не выполняйте команду за
него без этого одобрения. `ledger clean` удаляет только осиротевшие доказательства, а `ledger reset`
не очищает активный batch.

#### Подготовка batch

Coordinator берёт любую процедуру только из источников для агентов: этот скилл,
`.harness/orchestration/playbook.md`, `.harness/orchestration/roles/`, руководства в `.harness/instructions/`,
вывод `--help` и `remedy` CLI coordinator. Coordinator не берёт процедуру из русских документов для
людей (`backend-orchestration.md`, `site/docs/`, `ARCHITECTURE.md`, `site/docs/skills/`,
`site/docs/hooks/`). Coordinator не копирует соглашения из другого batch и не читает файлы ledger в
`.harness/orchestration/state/`. Состояние он читает только командами CLI (`batch list`,
`batch decision-packet`, `dispatch status`). Если эти источники не дают нужного шага, это блокер:
coordinator останавливается, сообщает о нём разработчику и не восстанавливает шаг сам.

Начинайте эти шаги только после pre-flight тикета из раздела «Контракт coordinator»
(блокеры, `status::in-progress`). Сначала прочитайте [`approval_policy`](../getting-started/settings/orchestration/policies.md) в [`.harness/orchestration.json`](../getting-started/settings/orchestration/index.md).
При `approval_policy: auto` прочитайте `references/auto-path.md` до шага 5: он определяет, кто
запускает [`batch approve`](../guides/orchestration/run.md) и даёт все последующие одобрения.

**Выбор flow.** Выберите flow тикета до шага 1. Не угадывайте его и не правьте тикет, чтобы записать
выбор. Файл flow — `<repo>/.harness/flows.json`.

- **Файла нет:** не передавайте `--flow`. Если тикет называет flow, отличный от `builtin-backend`,
  остановитесь и сообщите об этом.
- **Файл есть:** прочитайте раздел `## Flow` тикета (строку `**Flow:**` в локальном трекере). Затем
  сравните пути тикета с ролями-writer в стадиях каждого flow: UI-файлам подходит flow с
  `frontend-developer`, если он есть в проекте, остальным файлам — flow с backend-writer, например
  `developer`. Примените первое подходящее правило:
  1. Тикет называет несколько flow, ни один flow не подходит всем его путям или им не подходит flow,
     который дают правила 2 и 3: остановитесь и спросите разработчика. Укажите flow, который назван в
     тикете, если он есть. Тикет со смешанными путями предложите разделить через [`/to-tickets`](to-tickets.md).
  2. Тикет называет один flow: используйте его.
  3. Имени нет, а `default_flow` называет flow из `flows`: используйте `default_flow`.
  4. Имени нет, а `default_flow` равен `builtin-backend`: остановитесь и спросите разработчика, какой
     flow нужен.
- **Показ выбора.** Выполните [`harness flows . --flow <name>`](../reference/cli.md); ошибка команды — блокер. До
  `batch create` покажите разработчику имя flow, причину выбора (поле тикета, `default_flow` или ответ
  разработчика) и напечатанные стадии при любой `approval_policy`. Если во flow из файла нет стадии
  `qa` или стадии с `purpose: publish`, предупредите, что [`integration prepare`](../guides/orchestration/publish.md) и `/to-pull-requests`
  откажут его результату, и спросите, продолжать ли.
- **Передача.** Укажите выбранное имя в `--flow` у `batch create`; `batch preflight` этого флага не
  принимает. Если `batch create --supersedes` отклоняет `--flow`, потому что исходный batch создан без
  flow, покажите отказ и уберите `--flow`, как советует `remedy`.
- **Writer.** Если среди напечатанных стадий есть роль `frontend-developer`, передайте
  `--writer-role frontend-developer` в `batch preflight` и `batch create`. Для `builtin-backend`
  выбирайте исполнителя по разделу «Контракт coordinator».
- **Flow проекта.** Для flow из файла закреплённый граф заменяет постоянный порядок ролей этого скилла:
  следуйте `next_action` batch. Передавайте `--required-gate review`, только если в графе есть стадия
  ревью, и `--required-gate qa`, только если есть стадия `qa`. При `next_action: flow-gate` стадия
  `human-approval` всегда требует решения разработчика через `batch gate`. Стадию `review-gate` при
  `approval_policy: auto` вычисляет `batch auto-decide`; при любой другой политике предложите
  `batch review-gate` и запускайте его только с `--approved-by` и `--approved-at` разработчика.
- **Красный QA во flow.** Правило действует и для `builtin-backend`. При `approval_policy: auto` код
  возвращает writer сам `batch auto-decide`, если упала проверка кода и у стадии writer остались
  посещения; иначе он ставит batch на паузу. Во всех остальных случаях прочитайте отчёт `qa` и предложите
  маршрут по причине. Каждая предложенная команда требует одобрения разработчика. Если batch на паузе,
  перед командой `batch decide` предложите `batch resume-stop`.
  - **Причина в изменении.** Если у стадии `qa` есть переход `changes_requested`, предложите
    `batch decide --decision retry`: он возвращает код writer. Без этого перехода `retry` только
    повторяет стадию `qa`: предложите `batch decide --decision fail`, если переход `failed` ведёт к
    стадии writer, иначе `batch rewind --to <стадия writer>`.
  - **Причина в окружении.** Если у стадии `qa` есть переход `changes_requested`, не предлагайте `retry`:
    он тратит посещение writer. Когда окружение исправлено, предложите `batch decide --decision block`, затем
    `batch resume-stop`. Стадия `qa` без перехода `blocked` после этого повторяется на том же commit.
  - **У стадии writer не осталось посещений.** Ни `retry`, ни `batch rewind` не вернут код на эту стадию.
    Предложите `batch abandon` и новый batch.

1. **Integration ref.** Возьмите значение секции `## Integration Branch` тикета (строку
   `**Integration branch:**` в локальном трекере). Если её нет,
   возьмите `## Git base`. Если нет ни той, ни другой, возьмите ту же секцию родительского эпика.
   Если у тикета есть родительский эпик, а значения нет, это блокер: не выводите его из checkout или
   из памяти. Тикет без родительского эпика использует `base_branch`: не передавайте
   `--integration-ref`.
2. **Issue worktree.** Создайте его до `batch create`: `batch create` отказывает, если
   `git worktree list` не показывает worktree. Создайте его через `worktree create` и добейтесь
   `"writable": true` от `worktree check` до `batch create`. При отказе подготовьте сессию по
   инструкции для своего runtime и повторите проверку. Работайте из основного checkout.
3. **Scope batch.** Запустите `batch preflight` с теми же значениями `--ticket`,
   `--definition-of-done`, `--allowed-path`, `--expected-*`, `--dependency` и `--writer-role`, что
   и у `batch create`; флагов `--goal`, `--prohibited-change`, `--branch`, `--worktree`,
   `--integration-ref`, `--required-gate` и `--flow` у preflight нет.
   Сначала переведите тикет на английский: `batch create` отклоняет кириллицу в `--goal`,
   `--definition-of-done` и `--prohibited-change`. Команды, пути и ID оставьте дословными.
   Сопоставьте разделы тикета: каждый пункт `## Acceptance criteria` → `--definition-of-done`,
   каждый пункт `## Out of scope` → `--prohibited-change`, каждый пункт
   `## Non-Goals & Rejected Alternatives` родительского эпика → `--prohibited-change`, если тикет
   называет `## Parent: #<epic>`, пути из `## Contract touchpoints` и
   `## Relevant Files (Discovery Context)` → `--allowed-path` и `--expected-file`.

   **Цена пайплайна.** После успешного `batch preflight` и до `batch create` сравните метку
   `pipeline::full` с фактическим объёмом тикета. Покажите разработчику оценку: `expected_files` и
   `expected_changed_lines` из preflight, `## Story Points` тикета и `story_points.fast_threshold` из
   [`.harness/project.json`](../getting-started/settings/project.md). Если все ожидаемые файлы — документация или тексты скиллов (`*.md`,
   `docs/**`, `site/**`, `skills/**`) или Story Points не больше `fast_threshold`, предложите сменить
   метку на `pipeline::fast` в трекере и запустить `/fast-implement`. Решает разработчик: дождитесь
   ответа при любой `approval_policy`. Если он не выбрал `/fast-implement`, переходите к шагу 4, иначе
   остановитесь до `batch create`. Сами метку тикета не меняйте.
4. **Создание batch.** Повторяйте флаги-списки по одному разу на каждое значение.

   ```bash
   python .harness/orchestration/coordinator.py --repo . batch create \
     --ticket "#<ID>" --branch "feature/issue-<ID>-<slug>" --worktree "<absolute worktree path>" \
     --integration-ref "<integration-branch>" --goal "<English goal>" \
     --definition-of-done "<English item>" --prohibited-change "<English item>" \
     --allowed-path "<path or glob>" --expected-file "<path>" --expected-service "<service>" \
     --expected-changed-lines <N> --required-gate review --required-gate qa \
     --flow "<flow>"
   ```

   Передавайте `--flow`, только если flow выбран по правилам «Выбора flow».

   Обязательны `--ticket`, `--branch`, `--worktree`, `--definition-of-done`, `--prohibited-change` и
   хотя бы один `--allowed-path`. `--branch` должен соответствовать `branch_pattern`.
   `--expected-file`, `--expected-service` и `--expected-changed-lines` обязательны, если политика
   проекта требует оценок. Слишком большой тикет CLI отклоняет и печатает `remedy`.
5. **Одобрение batch.** `batch approve` переводит batch из `planned` в `awaiting-approval`. Шаг
   зависит от `approval_policy`:
   - `auto`: запустите `batch approve --batch <id>` сами, без `--approved-by` и `--approved-at`;
     одобрение записывает политика (`references/auto-path.md`).
   - Любая другая политика: нужно явное одобрение оператора. Покажите
     `batch approve --batch <id> --approved-by <operator> --approved-at <UTC time>`, как для
     `batch abandon`, и не запускайте команду за него.

**План коммитов.** Architect кладёт свой план в поле отчёта `commit_plan`. `report submit` отклоняет
план, который нарушает правила ниже или называет путь вне `allowed_paths` batch; accept закрепляет
план из отчёта. Файл плана передавайте, только если в отчёте плана нет. Закрепите его командой
`batch decide --batch <id> --decision accept --approved-by <operator> --approved-at <UTC time> --commit-plan-file <path>`.
Это решение одобряет оператор; никогда не подставляйте `--approved-by` за него. Файл плана рядом с
планом из отчёта должен содержать тот же план. Пишите файл в `.harness/.sandboxes/scratch/inbox/` или
в scratchpad сессии проекта `.harness/.sandboxes/scratch/sessions/<session_id>/scratchpad/`. Путь вне
репозитория и его worktree, например внешний scratchpad в `/tmp`, отклоняется. Файл это JSON-объект с
единственным ключом `commit_plan`: непустой список в порядке коммитов.

```json
{"commit_plan": [{"id": "tests", "summary": "Add failing tests", "expected_paths": ["tests/**"], "covers": [1]}]}
```

У каждой записи ровно такие поля:

- `id`: уникальный, до 64 символов из букв, цифр, `.`, `_`, `-`; первый символ буква или цифра;
- `summary`: непустой;
- `expected_paths`: непустой список относительных путей или glob, без ведущего `/` и без `..`;
- `covers`: непустой список номеров пунктов `--definition-of-done`, считая с 1, без повторов.

Каждый пункт definition of done должен попасть хотя бы в одну запись. Сломанный файл CLI отклоняет и
печатает ожидаемый формат.

#### Контракт coordinator

Определите тикет в трекере, issue-ветку и блокеры, не открывая второй batch на ту же работу. Статус
тикета входит в этот pre-flight: после проверки записи из раздела «Маршрут», до `batch create` и до
создания issue-ветки. Проверьте блокеры тикета при любой текущей метке. Если хоть один ещё открыт,
остановитесь, назовите их и убедитесь, что на тикете стоит `status::blocked`. Иначе замените метку
`status::*` на `status::in-progress` так же, как шаги 1–2 предполётной проверки `/fast-implement`, и проверьте, что
она единственная `status::*`. Неудачная запись метки это блокер, а не предупреждение.

До `batch create` запустите preflight на уровне batch с ограниченными ожидаемыми файлами, сервисами и
размером diff. Определите исполнителя по тикету и манифестам ролей. Для специализированной работы
передайте одинаковый `--writer-role database-migrations` или `--writer-role messaging-integration` в
`batch preflight` и `batch create`; по умолчанию исполнитель — `developer`. Если совместимым частям
нужны разные исполнители, заведите зависимые тикеты. Закрепите явный scope writer через
`--allowed-path` (повторяйте флаг; путь или glob внутри потолка записи developer). Batch с пересекающимися файлами работают параллельно в своих
worktree, а изменение вне scope отклоняется. Если preflight отклонил тикет, остановитесь и предложите
разработчику разделить его через `/to-tickets`. Никогда не поручайте architect выяснять, нужно ли было делить слишком большой тикет.
При `batch create` укажите `--required-gate review --required-gate qa`: полный конвейер implement
явно задаёт оба независимых gate, review по Standards/Spec и serialized clean-room QA. Для flow проекта
передавайте только те gate, которые называет «Подготовка batch» → «Выбор flow». До dispatch
write-роли (`developer`) проверьте, что эти обязательные gate записаны в `required_gates` batch. Если
их нет, остановитесь сразу и не отправляйте воркера в обход risk gate.

Для каждого handoff выберите checkout воркера и передайте его абсолютный путь как `--worktree` в
`dispatch preflight`. Покажите `batch decision-packet`, затем создайте одобренный неизменяемый brief.
Передайте тот же явный `--worktree` в `dispatch send`; code-review также сохраняет `--checkout`.
Preflight и send проверяют выбранный путь, ветку и startup SHA. Запустите воркера ровно в
`send.worker_worktree` механизмом runtime, который умеет работать в уже существующем каталоге.
Проверьте этот механизм до запуска: одно `isolation: worktree` не доказывает привязку к существующему
worktree. Если runtime не может выбрать этот checkout, сообщите о блокере.

Coordinator остаётся в основном checkout. Никогда не делайте `cd` в worktree из сессии coordinator,
даже в виде `cd <worktree> && …`: рабочий каталог shell сохраняется между командами, поэтому один
`cd` переносит всю сессию. Читайте файлы worktree по абсолютным путям: `git -C <abs worktree> …`,
`rg <pattern> <abs worktree path>` и инструменты чтения файлов с абсолютными путями. Если сессия всё
же сместилась, верните её `cd` в основной checkout до следующей команды. Выбранный путь это только
намерение; фактический рабочий каталог воркера доказывает self-report. Передайте воркеру
`report_staging_path` из brief дословно: роль, которой приходится угадывать место для отчёта, пишет
его вне проекта.

**Runtime Claude Code.** Инструмент Agent не умеет выбрать существующий checkout: субагент стартует в
основном checkout, а `EnterWorktree` там отказывает. Есть два пути; назовите, какой использует batch.

- `external` (строгий): задайте `transport` ролей воркеров как `external` в
  `.harness/orchestration.json` и отправляйте с
  `--adapter <main-repo>/.harness/adapters/claude_worker.py` (абсолютный путь). `dispatch send`
  запускает адаптер в `send.worker_worktree`, а адаптер запускает там headless `claude -p` с моделью,
  effort и `allowed_tools` из brief. Поэтому рабочий каталог воркера это issue worktree. Под runtime
  (brief с `execution`) адаптер ждёт воркера на переднем плане и выходит с его кодом; без
  `execution` он отсоединяет воркера. Промпт собирает адаптер. Для retry положите строки retry в файл
  внутри репозитория и передайте `--adapter-arg=--extra-prompt-file=<path>`. Слой разрешений может
  запретить запуск агента из сессии coordinator. Такой отказ это остановка: покажите разработчику
  точную команду `dispatch send` для его собственного терминала, затем продолжайте через
  `dispatch wait`.
- `in-process` (доказательство слабее): рабочий каталог субагента это основной checkout, поэтому
  проверка каталога из шаблона его остановит. Замените эту проверку в его промпте: пусть он узнаёт
  top-level, ветку и HEAD через `git -C <worker_worktree>`, запускает каждую команду через `git -C`
  или `cd <worker_worktree> &&` и указывает абсолютные пути ко всем файлам. Тогда его self-report
  доказывает checkout, в котором он работает, а не его рабочий каталог; скажите об этом в итоговом
  отчёте.
  - Профиль скиллов: субагент Claude Code наследует список скиллов родителя (проверено на Claude
    Code 2.1.332). Поэтому субагент `in-process` видит набор coordinator-сессии: профиль
    `interactive` основного checkout, а без `interactive` — весь `.harness/skills`, плюс скиллы вне
    проекта, которые видит родитель. Brief всё равно закрепляет `skill_profile` и
    `skill_profile_sha256` для этой роли, но ни снимок, ни профили `worker.roles` и `worker.default`
    набор субагента не сужают. Если роль должна работать со своим профилем, выберите для неё путь
    `external`. Внешний worker получает суженный набор, только когда его adapter применяет снимок
    brief.

**Тест-автор в полном маршруте** (`references/test-author.md`). Маршрут (preflight, исполнитель,
разрешение brief, корень логов, launcher для `in-process` и отказы) задаёт роль developer:
`.harness/orchestration/roles/references/developer-test-author.md`. Цикл описан в
`../tdd/references/test-author.md`. Coordinator готовит только следующее:

- Установите harness проекта ровно в `send.worker_worktree` до dispatch и включите там `test_paths`
  и `test_runner`. Никогда не копируйте runtime-состояние или доверие основного checkout.
- Дайте developer `Agent(test-author)` в `tool_policy.roles.developer` или оставьте переопределение
  проекта, которое уже это разрешает. Инструменты при запуске не расширяются.
- В промпте воркера сошлитесь на файл роли и не пересказывайте маршрут. Недоступный автор оставляет
  обычный TDD и никогда не создаёт блокер и не меняет Rust ledger.

`dispatch send` сверяет флаги адаптера с его `dispatch --help` до handoff и отклоняет
неподдерживаемый флаг. Исправьте значения `--adapter-arg` и отправьте тот же одобренный dispatch ещё
раз. Покажите `limitation` из `adapter_preflight` в результате send, если он есть. Чтобы
диагностировать app-server runtime без воркера, запустите `dispatch runtime-probe`; его результат это
доказательство, а model self-report воркера всё равно обязателен.

Coordinator никогда не пишет код фичи и не чинит состояние вручную. Report это доказательство, а не
разрешение двигаться дальше. Architect идёт раньше developer; принятый candidate проходит
обязательные gate review, QA и publish. Write-роль, которая остановилась до изменений, возвращает
честный отчёт `outcome: blocked`: он привязан к проверенному коммиту checkout, `changed_files` пусты,
проверки не запускались. Decision packet coordinator возвращает явный маршрут восстановления
(`retry`, `block` или выбранный человеком `abandon`), не регистрирует candidate и не ослабляет
проверку отчётов `completed`.

Перед каждым dispatch write-роли неизменяемый brief несёт упорядоченный план коммитов. Каждая запись
описывает одно логическое изменение, которое можно проверить отдельно, его ожидаемые файлы и пункты
DoD, которые оно закрывает. Одну запись используйте, только если всё одобренное изменение нельзя
разделить. Coordinator выводит по одной записи на пункт DoD; чтобы взять план architect, закрепите его
при accept architect командой `batch decide --decision accept --commit-plan-file <path>`.
Восстановление сохраняет принятый план или заменяет его новым одобренным планом, который объясняет
изменённую границу. Completion report developer сопоставляет каждый созданный коммит с записями,
которые он закрывает. Если сопоставление не один к одному, нужны `dod_coverage` и
`divergence_justification`. Отчёт с пунктом `not_covered` можно принять только через
`override-warning` с note, отличной от `none`, или вернуть через `retry`. Отчёт, у которого
`changed_files` лежат вне `write_paths` brief, записывается с элементом `scope_warnings` и
принимается только так же. Не сливайте несвязанные реализацию, тесты, документацию или правки типов в
один восстановительный коммит только потому, что они вместе попали в индекс.

Следуйте настроенной политике одобрения. При `manual_all` каждый переход требует явного одобрения:
покажите decision packet, спросите и ждите. При `low_risk` чистый завершённый отчёт batch, чьи
allowed paths лежат внутри `low_risk_paths`, coordinator принимает сам с аудируемым решением политики,
и следующий подходящий dispatch может быть уже одобрен. При `milestone` чистые отчёты вне вех QA,
publish и риска тоже принимаются автоматически; на остальных вехах остановитесь. Продолжайте с
записанного `next_action` и не просите оператора повторить решение политики. Блокеры, упавшие
проверки, risk triggers, findings review и publish по-прежнему требуют ручного решения, где оно
положено. Никогда не пишите `--approved-by` за оператора и не пересказывайте решение, которого он не
принимал. `human_approval_gate: tty` требует подтверждения в терминале оператора для переходов, которым
ещё нужно одобрение человека. Выбирая маршрут восстановления для `retry` или `abandon`, покажите
`route_preview` из decision packet (с `--reason-category` или `--retry-role`, которые вы собираетесь
передать в `batch decide`) и следуйте таблице Recovery route в `.harness/orchestration/playbook.md`
(ситуация → маршрут → кто одобряет → доказательства). Если маршрут — `rebase` (`next_action: rebase`,
он же `route_preview.accept`), создайте `dispatch create --role rebaser`; после принятого отчёта
выполните оценку риска и переходите к QA, а не к новому code-review. Сообщайте о каждом сбое запуска под его
классификацией (неподдерживаемый флаг, отсутствующий или отклонённый self-report, capacity,
rate-limit, service-unavailable) вместе с маршрутом восстановления.

Если runtime store удерживает batch (attention `operational-hold` или отказ, чей `REMEDY` называет
recovery), запустите `recovery status --batch <id> --json`, устраните причину, разрешите открытое
attention и выполните `recovery resume --batch <id>`. Recovery не перезапускает принятый этап и не
запускает воркера: продолжайте командой из поля `next`, которую она печатает. Отказ
`ambiguous-effect` ждёт решения человека. После правки конфигурации перед следующим переходом
выполните `config validate --canonical --json`. Подробности: раздел «Operational hold and recovery
commands» в `.harness/orchestration/playbook.md`.

При `approval_policy: auto` coordinator принимает каждое решение пути по политике и записывает его
как `policy:auto`; следуйте разделу «Automatic path» в `.harness/orchestration/playbook.md`. Не пишите
`--approved-by` и `--approved-at`: запускайте `batch approve`, `dispatch create` и плановый
`dispatch resume --trigger` без них. Для каждого ожидающего отчёта, который цепочка `report submit`
или [`qa run`](../guides/orchestration/qa.md) не приняла, включая отчёт publish, запустите `batch auto-decide --batch <id>`. Перед
`batch auto-decide` по отчёту developer с упавшей проверкой выполните проверку из раздела «Упавшая
проверка, которую дифф может не вызывать» ниже. Это единственное исключение: если доказательства
показывают, что падение вызывает не дифф, `batch auto-decide` не запускайте и ждите решения
разработчика — при `auto` это одобрение человека. Вопрос о цене пайплайна задаётся до `batch create`,
то есть раньше автоматического пути, который начинается с `batch approve`. Передавайте только:

- `--commit-plan-file` с точной копией плана architect, только если в отчёте нет `commit_plan`;
- `--findings-file` для findings coordinator по отчёту developer;
- `--bug-ticket` после того, как вы завели или нашли bug-тикет на инструмент через CLI трекера;
- `--block-bypass --note`, если роль обошла блокировку.

Ничего другого не передавайте и никогда не выбирайте решение сами. После отказа команды запустите
`batch auto-report --batch <id>`, чтобы увидеть доказательства. Эта read-only команда не записывает
остановку. Если она показывает `observed_stop`, запустите `batch auto-decide --batch <id>`, чтобы
записать паузу даже без ожидающего отчёта, затем снова покажите `batch auto-report`. На этой паузе
автоматический путь заканчивается, пока его не вернёт восстановление человеком. Проверьте `batch decision-packet`, `dispatch status` и
`ledger validate`, прежде чем предлагать ожидание, исправление запуска, одобренный человеком
`batch resume-stop` или `batch rewind --to <gate>` для повтора более раннего gate. Если
инфраструктурный бюджет исчерпан, batch остаётся на паузе до такого решения человека. Используйте
процедуру «Operator recovery» из playbook. Исходная остановка остаётся в истории; все дальнейшие
одобрения, включая распознанные продолжения после 429, идут по `manual_all`, если команда
восстановления человека не содержит `--resume-auto`. Предлагая человеку `batch resume-stop`
или `batch rewind`, добавляйте `--resume-auto`, если он не просил оставить batch ручным; тогда
автоматический путь продолжает `batch auto-decide`. Учитывайте одобрение, которое человек уже явно
дал в этой сессии на конкретную операцию; никогда не придумывайте его и не пишите в `--approved-by`
имя человека для шага, который он не одобрял.

Если отчёт стадии `blocked` только из-за сбоя инфраструктуры, а работа выглядит законченной
(например, коммиты developer соответствуют плану), человек может решить
`batch decide --decision accept-conditional --infrastructure-failure --note <cause>`. Конвейер идёт
дальше, как после `accept`, но стадия остаётся открытым условием. Его должен независимо закрыть
более поздний accept code-review или qa; пока условие открыто, publish отказывает. Никогда не
выбирайте это решение сами и предпочитайте `resume-stop`, если стадию можно просто перезапустить.

Воркер, который обошёл блокировку hook или инструмента (другой формой команды, другим инструментом,
файлом-скриптом, `eval`, другим интерпретатором или разбиением команды), нарушает протокол. Такой
отчёт нельзя принять или закрыть через warning-override; запишите нарушение в `--note`. Для architect
или developer (включая publish) решите `retry` с категорией причины developer (не `tooling`) или
`block`. Для read-only роли code-review, qa или verification передайте
`--reason-category block-bypass` в `batch decision-packet`, а когда его `route_preview.retry.route`
равен `bypass-rerun`, и в `batch decide --decision retry`. Та же стадия повторяется на том же SHA,
без нового candidate и без расхода developer retry. Её новый dispatch требует явного одобрения при
любой `approval_policy`, кроме `auto`.

Отчёт, который вместо этого остановился с `tooling_blocker`, сначала проверьте до retry: его
`command` законна по brief (allowed paths и политика инструментов), а `message` её отклоняет. Если это
ложное срабатывание, заведите или найдите bug-тикет на инструмент через CLI трекера (инструмент,
команда, сообщение, ID dispatch), укажите его в `--note` и выполните `batch decide --decision retry`,
когда `route_preview.retry.route` равен `tooling-retry`. Та же стадия повторяется на том же SHA
(developer продолжает от своего последнего коммита), и `retry_policy.max_developer_retries` не
расходуется. Незаконная команда не ложное срабатывание: делайте retry с той категорией причины
developer, которую подтверждают доказательства. Attention `tooling-retry-repeated` поднимает третий
подряд tooling retry на одном candidate; разрешайте его только после исправления инструмента.

**Упавшая проверка, которую дифф может не вызывать.** Если в отчёте developer есть проверка с
`checks_run[].result: fail`, выясните, вызывает ли падение дифф. Делайте это до `batch auto-decide`
при `approval_policy: auto` и до предложения `retry` при любой другой политике:

1. Назовите упавшие тесты по доказательствам проверки или её логу.
2. Получите дифф кандидата: `git -C <abs issue worktree> diff --name-only <batch base>..<candidate>`.
   Падение связано с диффом, если дифф меняет упавший тестовый файл, модуль, который этот тест
   импортирует, или конфигурацию тестов (`conftest.py`, `pyproject.toml`, `uv.lock`).
3. Запустите только упавшие тесты на кандидате из сессии coordinator, не меняя её рабочий каталог:
   используйте собственный параметр команды, например
   `env -C <abs issue worktree> <test command> <failed test ids>`. Если они снова падают, запустите
   их так же на базе batch.

Запишите доказательства на английском в файл findings в `.harness/.sandboxes/scratch/inbox/` в
формате `--findings-file` (`{"findings": [{"summary", "files", "expected_evidence"}]}`): упавшие
тесты, файлы диффа, каждый прогон с коммитом, результатом и длительностью и известные отличия
окружения воркера (например, его песочницу). Если доказательства показывают, что падение вызывает
дифф, продолжайте через `batch auto-decide` или обычный `retry`.

Если дифф не затрагивает ни один упавший тест, а тесты проходят отдельно или падают и на базе,
повтор developer код не исправит. Принять такой отчёт нельзя: упавшая проверка — это сбой
`code_test`, поэтому `accept-conditional` и `override-warning` его отклоняют, а любой `retry` — это
повтор developer. Не запускайте `batch auto-decide` и не предлагайте `retry`: покажите
доказательства разработчику и дождитесь его выбора.

- Сначала исправить окружение (или проверки брифа), затем выполнить
  `batch decide --decision retry --note <файл findings и причина>`. Повтор developer перезапускает
  проверки без изменения кода и сдаёт `outcome: blocked` с пустым `commit_map` и без упавших
  проверок. Для такого отчёта предложите
  `batch decide --decision retry --reason-category verification-infrastructure`: маршрут
  `verification` перезапускает проверки только на чтение на том же кандидате. Либо разработчик
  решает `batch decide --decision accept-conditional --infrastructure-failure --note <cause>` (см.
  выше); после этого `batch carry-over --batch <id> --findings-file <path>` передаёт доказательства
  в code-review как перенесённый пункт.
- Либо `block` batch.

Если вы нашли дефект в чистом отчёте developer, чей DoD выполнен внутри его allowed paths, не делайте
retry. Примите отчёт через `batch decide --findings-file <path>`, а после auto-accept по политике
выполните `batch carry-over --batch <id> --findings-file <path>`, пока dispatch code-review ещё не
создан. Finding попадает в brief code-review как перенесённый пункт (маршрут `carry-over`), а
единственный developer retry тратится после review. Делайте retry отчёта developer без accept только
при невыполненном пункте DoD или изменении вне scope.

Каждый воркер записывает model self-report, и за ним следит событийный watchdog. Эти факты служат
доказательствами и никогда не дают повода править неизменяемый brief.

Используйте общий ID [Context Package](../guides/orchestration/context.md) из brief для architect, developer и возобновлённых сессий
воркеров, пока закреплённые base/candidate не изменились. До эскалации читайте только его стартовые
файлы и прямо упомянутые символы. Изменённый candidate получает один новый общий пакет для своего
review, а не дубль для каждой роли. Продолжения и retry останавливаются на бюджете проекта; 429 не
исключение из этого бюджета.

Между send и report запускайте `dispatch wait`. `stale`, несовпадение модели или worktree, изменённый
снимок harness и упавший детерминированный gate это блокеры для coordinator, а не повод для широкого
восстановления силами LLM. Молчание или timeout не доказывают, что воркер остановился.
Жив ли воркер, показывает только `dispatch status --dispatch <id>`: `startup.worker_state`,
`execution.state` у воркера под надзором runtime, `heartbeat_at` и `stale`. Не считайте
доказательством `ps`, `pgrep` или `kill -0` из сессии coordinator: песочница Claude Code запускает
каждую команду в отдельном PID namespace, поэтому `ps -g <pgid>` пуст даже для живого воркера, чей
heartbeat продолжает приходить.
`batch resume-stop` отказывает воркеру, чьё состояние `startup` равно `live` или `unknown`:
остановите его через runtime и повторите команду с `--runtime-stopped`. Transport `in-process` и
external сохраняют один и тот же контракт brief и доказательств.

Занятый ledger (`ledger is locked by another operation` или `ledger_busy` от `dispatch status`)
это временное состояние: повторите `dispatch wait` или `dispatch status`. Если переданный результат
`report submit` содержит `completion`, отчёт уже записан: никогда не просите воркера отправить его
снова. Выполните его `command` (`report complete --dispatch <dispatch-id>`) сами и повторяйте, пока ни
один шаг не упадёт; команда идемпотентна. Если упавший шаг требует человека, следуйте его remedy.
Никогда не удаляйте блокировку ledger или файлы состояния вручную. Блокировку, которая не
освобождается, снимает `coordinator.py --repo . ledger release-lock`; команда отказывает, если
процесс-владелец жив. `ledger lock-status` показывает владельца и время до освобождения по timeout и
не захватывает блокировку. Для блокировки остановленного воркера из sandbox покажите оператору готовую
к копированию команду
`ledger release-lock --force --approved-by <operator> --approved-at <time> --reason <why>`. Это его
действие, а не ваше, при любой `approval_policy`.

В эпоху runtime store coordinator разных batch пишут параллельно и читают из снимков.
`revision_conflict` по `generation` значит, что другая команда первой приняла решение по всем batch:
повторите команду. QA lane это lease с fencing token и heartbeat (`lease_ttl_seconds`). Истёкший
lease мёртвого владельца (`owner-dead`) не требует `--force`: его снимает следующий `qa run` или
обычный `ledger release-lock`. `[lease_held]` с `stale_heartbeat=true` значит, что владелец может быть
жив (`owner-alive`, `owner-pid-reused`, `owner-in-other-environment`, `owner-unknown`). Такой lease
никогда не освобождается автоматически; его снимает только `ledger release-lock --force` или
`qa clear-stale-lease` оператора. `harness-runtime serve` должен работать в PID namespace, который
видит процессы coordinator.

Никогда не запускайте `harness-runtime serve` из своего Bash. В Claude Code его запускает hook
`runtime-autostart` перед первой командой coordinator и освобождает в конце хода; в Codex
и на Windows его запускает разработчик. При предупреждении `[runtime-autostart-failed]` или отказе
`[runtime_unavailable]` остановите маршрут и передайте разработчику причину, remedy и путь к журналу
(`<repo-id>.serve.log`).

#### Внешний запуск и наблюдение

Используйте поставляемый пример явно: `--adapter .harness/orchestration/adapters/claude_code.py`;
`claude` и `codex` это исполняемые файлы runtime, а не адаптеры. Прочитайте раздел «Observable
external workers» в playbook: требование видимой консоли, явный выбор фонового режима, нативная проба
доступа и режим sandbox на один вызов. Проба на стороне родителя не доказывает доступ sandbox
инструмента воркера. Запустите нативную пробу воркера до работы над фичей; постоянный EROFS/EPERM
требует починки окружения.

Сигналы жизненного цикла получайте через `dispatch wait`. Консоль и `dispatch observe` читают
существующие события локально: никаких дополнительных вызовов модели, промптов о прогрессе агента или
логов в контексте модели. Для воркера под надзором `dispatch logs --dispatch <id> --follow` печатает
события его run-лога строками JSON до конца выполнения и не держит блокировку ledger. У воркера
`in-process` нет потока событий (об этом говорит `stream_reason`); следите за его self-report,
heartbeat и `checkpoints`, которые перечисляет `observe`. Доказанный ранний выход идёт по пути
auto-report → auto-decide → человеческий `resume-stop --restart`. Одно подтверждение покрывает только
неизменённого преемника и никогда не сбрасывает инфраструктурный бюджет. Готовый, но не отправленный
отчёт идёт по разделу playbook «Delivering a worker report after a tool refusal», а не через новый
запуск developer. Сохраните исходные результаты файлов и проверок и происхождение передачи.

Внешний worker, чей brief закрепляет `skill_profile`, видит только скиллы профиля. Его adapter
сверяет SHA-256 каждого `SKILL.md` основной копии со снимком и при расхождении отказывает в запуске;
предложите dispatch заново. Затем adapter направляет ссылки worktree на
`.harness/.sandboxes/skill-sessions/<dispatch>/` с флагом `skip-worktree` до выхода worker-а
(`issue-worktree.md` → «Ссылки профиля скиллов»). Brief с `rebase_target_commit` и контейнерный
исполнитель запускаются без профиля. Если runtime остановлен, ссылки восстанавливает
`dispatch cancel --runtime-stopped`.

#### Остановка

Прежде чем звать человека из-за ошибки, выполните [`references/error-stops.md`](#error-stops):
не больше двух попыток восстановления по `FMEA:`, а на остановке (для ошибки без `FMEA:` — сразу)
— фаза RCA с баг-тикетом и следующий свободный тикет.

#### Промпт воркера

Каждый промпт воркера это шаблон ниже, заполненный из результата `dispatch send` и вызова CLI,
которым dispatch отправили. Задачу несут brief и Context Package; промпт дополнительно несёт
обязательный жизненный цикл. В `<coordinator CLI>` подставьте исполняемый файл Python, абсолютный путь
`coordinator.py` и абсолютный `--repo` (плюс `--state-dir`, если он задан) этого dispatch.
Экранируйте пути для shell воркера. Адрес ledger оставьте тем же, даже если воркер работает в другом
worktree. Интервал heartbeat скопируйте дословно из `dispatch send.heartbeat.every_seconds`.

```text
You are the <role> worker for dispatch <dispatch_id>.
Brief: <brief path from dispatch send>
Report staging path: <report_staging_path from dispatch send, verbatim>
Coordinator CLI: <coordinator CLI>
Expected worker checkout: <worker_worktree from dispatch send, canonical absolute path>
Expected startup SHA: <worker_snapshot_commit from dispatch send>
Before task work, run git rev-parse --show-toplevel, git branch --show-current and git rev-parse HEAD
in your runtime's current directory. Compare the top-level path and HEAD with the expected values
above, and the branch with the brief. Stop on any mismatch; do not reset Git history or claim
another checkout as your actual directory. Confirm your active model and the probed Git top-level:
<coordinator CLI> dispatch self-report --dispatch <dispatch_id> --model "<actual active model>" --worktree "<probed Git top-level>"
Proceed only after a successful self-report; escalate a mismatch or unavailable model identity.
Immediately after self-report and at least every <heartbeat.every_seconds> seconds while working, run:
<coordinator CLI> dispatch heartbeat --dispatch <dispatch_id>
Context Package <context_package_id>: start from its summary in the brief. Read only the indicated
start_line–end_line ranges needed for the task.
For more, read one section of the pinned package:
<coordinator CLI> context-package show --dispatch <dispatch_id> --section <section>
(for example related_tests, precedent_cards, memory or goal).
Work within the brief; escalate a blocker for anything the brief and the package leave out.
Before your final reply, write the completion report JSON to the exact report staging path using
the common and role-specific report contract, with report_language: ru.
Use exact English enums: outcome = completed | blocked | failed; checks_run[].result = pass | fail | not_run.
Set blockers and risks (also in every review axis) to {"status": "none", "details": ""} when absent,
or {"status": "present", "details": "<Russian description>"} when present. A none status requires empty
details; present requires a non-empty description. Put other explanations in output. Strings, translated
statuses, passed and not-run are invalid; no aliases or old report formats are accepted.
Then run:
<coordinator CLI> report submit --compact --file "<report_staging_path>"
Confirm the ledger receipt in one line. Relay any blocked transition or required next action.
If submission fails before recording, return the command and error as a blocker; keep the report file.
If the result includes completion, relay it to the coordinator for report complete; the report is
already recorded, so submit it only once. Chat text alone does not complete the dispatch.
```

Retry architect читает `retry_reason` из своего неизменяемого brief. Coordinator обязан записать
непустую английскую `batch decide --note`; эта note, исходный dispatch и digest решения привязываются
к следующему переходу. Исторические или структурные retry без note человека несут вместо неё
запечатанное обоснование маршрута с явным источником; никогда не называйте его объяснением человека.
Не добавляйте дополнительный файл промпта и не читайте TMPDIR, который зависит от sandbox. Явный
retry человека с непустой note подтверждает только неизвестную причину этого решения; остальные
findings attention остаются независимыми.

Developer retry добавляет две строки из `retry_start` своего `dispatch preflight`:

```text
Retry handoff: <retry_start.handoff, verbatim JSON>
Retry starting files: <paths from retry_start.starting_files>
```

Этот жизненный цикл обязателен для каждой новой или возобновлённой сессии воркера, включая
developer retry. Продолжение, которое остановилось на checkpoint, следует протоколу checkpoint вместо
отправки completion report. Финальный ответ без записанного completion или валидного checkpoint
coordinator считает незавершённым handoff и запрашивает недостающий протокол у той же доступной
сессии воркера.

Большие документы (каталог ролей, `playbook.md`, `git-workflow.md`) и прежние отчёты попадают к
воркеру только диапазонами секций Context Package или через retry handoff. Brief developer несёт
принятый дизайн architect в `accepted_design`; не пересказывайте его в промпте. Промпт поручает ровно
свой brief, а для retry ещё блокирующие findings из handoff (developer) или строку причины retry
(architect).

Developer retry всегда стартует новой сессией из компактного handoff и никогда не продолжает историю
прежней сессии developer. Decision packet preflight несёт `retry_context_estimate` и
`retry_context_warning` retry как доказательства; они никогда не блокируют dispatch. Code-review и QA
остаются новыми независимыми сессиями; по этому шаблону строится только их промпт. Handoff, порог
smart zone и компактизацию определяет раздел playbook «Developer-retry handoff».

#### Авторитетные руководства

Это короткий контракт coordinator, а не второе руководство по оркестрации. Полные правила это
module-owned guidance:

- `.harness/orchestration/playbook.md` отвечает за жизненный цикл, полномочия, неизменяемый brief,
  доказательства завершения, параллелизм и правила метрик.
- `.harness/orchestration/roles/` отвечает за границу, обязательные доказательства и триггер
  специалиста каждой роли.
- Вывод `--help` и `remedy` CLI coordinator отвечает за синтаксис команд и операционное
  восстановление.
- `.claude/rules/git-delivery.md` задаёт обязательные правила веток, коммитов, merge и подтверждения
  PR; `.harness/instructions/git-workflow.md` описывает процедуру issue-ветки, push и PR.
- `references/issue-worktree.md` отвечает за создание issue worktree и его восстановление.

Следуйте этим файлам, не дублируя и не ослабляя здесь их правила. В частности, не придумывайте
метрики токенов: используйте только телеметрию, которую наблюдал провайдер или runtime, и сохраняйте
пометки об отсутствующих данных.

#### Завершение

После принятого publish запишите integration-связь, пока ветку не смержили и не удалили:
`python .harness/orchestration/coordinator.py --repo . integration prepare --ticket "#<ID>" --branch "<issue-branch>"`
(добавьте `--batch <batch-id>`, если ветку публиковали несколько batch). Команда пишет только
неизменяемую integration-запись, и её безопасно повторять. Если она отказала, передайте разработчику
её remedy и не обходите его. Никогда не правьте завершённый batch и его отчёты вручную.

Если во flow этого batch есть стадия `pr-preparation`, затем выполните
`batch pr-handoff --batch <id>`. Команда проверяет, что подтверждение PR разработчиком по-прежнему
относится к опубликованному candidate. Вместе с предложением `/to-pull-requests` покажите подтверждённые
заголовок, описание и целевую ветку; если она отказала, передайте её remedy.

При `approval_policy: auto` сначала покажите итоговый отчёт `batch auto-report --batch <id>`
(решения, принятые риски, findings, retry, бюджет, покрытие DoD, результаты review и QA). Затем
предложите `/to-pull-requests <ticket>`. Не запускайте его автоматически, не открывайте и не мержьте
PR, не пишите в integration-ветку и не закрывайте тикет этим скиллом. PR требует явного подтверждения
разработчика при любой `approval_policy`; auto-merge запрещён. Оставьте на тикете
`status::in-progress`: заменить её на `status::done`, закрыть тикет и перевести разблокированные зависимые
тикеты в `status::ready` должен `/to-pull-requests` после мержа.

</div>

### Worktree задачи coordinator (`references/issue-worktree.md`) { #issue-worktree }

Прочитайте это перед `batch create` и всякий раз, когда сессии нужен доступ на запись в существующий worktree задачи. Это процедура coordinator; worker готовит свой checkout по разделу «Окружение worker checkout» в [`.harness/instructions/worktrees.md`](../agents/worktrees.md), а правила веток — в `.harness/instructions/git-workflow.md`.

Coordinator (`/implement`) обязан создать worktree задачи до `batch create`. `batch create` отказывает, если `git worktree list` не показывает worktree: `worktree '<path>' is not registered by git worktree`. Coordinator выполняет команды ниже в основном checkout и в новом worktree не работает:

```bash
git fetch origin <integration-branch>
python .harness/orchestration/coordinator.py worktree create --repo . \
  --branch feature/issue-<ID>-<slug> --base origin/<integration-branch>
harness worktree-venv . .harness/.sandboxes/worktrees/issue-<ID>-<slug>
```

- Если трекер — GitHub, сначала создайте ветку как связанную ветку тикета, чтобы каждый PR из неё
  попадал в раздел Development тикета: выполните `gh issue develop <ID> --name
  feature/issue-<ID>-<slug> --base <integration-branch>`, затем `git fetch origin
  feature/issue-<ID>-<slug>` и передайте в `worktree create` параметр `--base origin/feature/issue-<ID>-<slug>`.
  Если `gh issue develop` отказывает, потому что ветка уже есть, оставьте ветку, выполните команды
  выше и сообщите разработчику, что тикет к ней не привязан.

- `worktree create` просит `harness-runtime` выполнить `git worktree add --no-track -b <branch> <path> <base>`. Runtime работает вне песочницы агента. Песочница монтирует `.git/worktrees` только для чтения, поэтому собственный `git worktree add` coordinator останавливается там на полпути. Путь по умолчанию — `.harness/.sandboxes/worktrees/<последний сегмент ветки>`; путь вне этого каталога runtime отклоняет. Повторная команда отвечает `"created": false`. `worktree remove --path <worktree>` так же удаляет чистое управляемое worktree и сохраняет его ветку.
- Если runtime отвечает `protocol_unsupported` или `unknown_operation`, он старше этой команды. Обновите и перезапустите `harness-runtime` или попросите разработчика выполнить `git worktree add --no-track -b feature/issue-<ID>-<slug> .harness/.sandboxes/worktrees/issue-<ID>-<slug> origin/<integration-branch>` в терминале вне песочницы.

- `<integration-branch>` берётся из раздела `## Integration Branch` задачи. Если раздела нет, берите значение `## Git base`, затем тот же раздел родительского эпика. Для задачи без эпика берите `base_branch` из `.harness/project.json`. Если у задачи с эпиком значения нет, остановитесь и сообщите о блокере. Не угадывайте его.
- В ручной команде `git worktree add -b` флаг `--no-track` обязателен. Без него команда записывает upstream новой ветки в `.git/config`. В песочнице `.git/config` может быть защищён от записи, и тогда команда остановится на полпути: ветка есть, а worktree нет.
- `git push -u origin feature/issue-<ID>-<slug>` (см. [git-workflow.md](../agents/git-workflow.md#2-workflow-sequence), шаг 2) позже задаёт upstream. Он тоже пишет в `.git/config`, поэтому в песочнице может упасть так же. В таком случае выполните `git push origin feature/issue-<ID>-<slug>` и сообщите разработчику, что upstream не задан.
- `harness worktree-venv` делает `.harness/.venv` worktree символической ссылкой на venv основного checkout, поэтому проверки brief, например `make lint`, запускаются без `make bootstrap`. Ссылка создаётся, только если `uv.lock` и `pyproject.toml` worktree совпадают с основным checkout. Иначе команда отвечает `"status": "refused"`, называет расходящиеся файлы и remedy: отдельный venv в worktree (`UV_PROJECT_ENVIRONMENT=.harness/.venv uv sync --locked`). Не запускайте `make bootstrap` в worktree со ссылкой на venv: через ссылку он пересинхронизирует venv основного checkout. После восстановительного `git worktree add` ниже выполните команду снова.
- В `batch create` передайте абсолютный путь worktree как `--worktree`, ветку как `--branch` и integration-ветку как `--integration-ref`. Для задачи без эпика `--integration-ref` не указывайте.

**Право записи сессии.** Координатор работает из основной копии репозитория. После
создания зарегистрированного worktree задачи выполните команду запуска из терминала оператора.

```bash
python .harness/orchestration/coordinator.py --repo . worktree prepare \
  --runtime codex --worktree <issue-worktree> --launch
```

Для Claude Code укажите `--runtime claude`. Вызов без `--launch` готовит каталоги и печатает
аргументы запуска. До старта команда создаёт каталоги состояния координатора, отчётов и brief,
прогонов QA и тестов, логов и кэшей npm и Playwright.

- **Codex** получает именованный профиль родительской сессии. Профиль даёт запись в выбранный
  worktree, Git-метаданные, необходимые для коммита, и подготовленные служебные каталоги.
  На Linux сетевое ограничение Codex по умолчанию блокирует и Unix-сокет `harness-runtime`.
  Если политика разрешает доступ, добавьте `--network-access enabled`. При выключенном сетевом
  прокси Codex этот флаг даёт командам прямой доступ к сети.
- **Claude Code** получает служебные каталоги явными путями записи при запуске: они остаются
  доступными, пока `EnterWorktree` переносит сессию в worktree. Затем сессия вызывает
  `EnterWorktree` с `path` существующего worktree и сразу `ExitWorktree` с `action: keep`.
  Сессия возвращается в основную копию и сохраняет доступ на запись в worktree и его
  Git-метаданные. Между двумя вызовами не запускайте команды координатора. Новая сессия
  повторяет пару. Субагент, запущенный с `isolation: worktree`, войти в существующий worktree не
  может. В уже открытой сессии Claude Code подготовьте каталоги и вызовите ту же пару.

Перед отправкой роли выполните проверку записи через инструмент оболочки координатора внутри его песочницы.

```bash
python .harness/orchestration/coordinator.py --repo . worktree check \
  --worktree <issue-worktree>
```

Дождитесь `"writable": true`. Команда проверяет запись в checkout, его Git-каталог и общие
служебные каталоги. Перед отправкой in-process-воркера `dispatch send` повторяет проверку каталогов
отправляемой роли, а для роли на запись также проверяет доступ к worktree. Каждой роли нужны
состояние координатора, каталоги brief и отчётов и `runs/qa`; разработчику нужен ещё `runs/tests`.
Если обязательный путь — symlink или не каталог, запуск отклоняется (`required path is a symlink`).
Логи, кэши и прогоны, которые роли не нужны, необязательны: такой каталог-symlink, не каталог или
каталог без права записи не получает разрешения, строка `warning: ... not granted` называет его, и
работа продолжается. При отказе исправьте доступ к указанному в ошибке пути и повторите проверку.

**Коммит через runtime.** Если сессия может писать в worktree, но не в его служебный каталог Git,
`batch create`, `dispatch preflight` и `dispatch send` всё равно допускают роль на запись, когда
`harness-runtime` отвечает по протоколу 1.9 или новее. Тогда исполнитель коммитит не через
`git add` и `git commit`, а командой координатора:

```bash
python .harness/orchestration/coordinator.py --repo . worktree commit \
  --path <issue-worktree> --message "feat: <summary>" [--pathspec <path> ...]
```

Runtime индексирует все изменения worktree или только пути `--pathspec`, понимая их буквально, и
коммитит в ветку worktree с выключенными hooks. Длинное сообщение передавайте через
`--message-file`; файл держите вне worktree, иначе он попадёт в коммит.

Rebase и merge выполняются так же:

```bash
python .harness/orchestration/coordinator.py --repo . worktree rebase --path <issue-worktree> \
  --onto <target> --upstream <old base>      # или --continue, --skip, --abort
python .harness/orchestration/coordinator.py --repo . worktree merge --path <issue-worktree> \
  --revision <commit> [--message "<title>"]  # или --continue, --abort
```

Конфликт — обычный ответ, а не ошибка: `in_progress` равен `true`, `conflicts` перечисляет
неслитые пути, а `git_output` содержит вывод Git. Исправьте эти файлы и отправьте `--continue`:
команда индексирует все изменения worktree. Rebase никогда не делает autostash и не двигает другие
ветки, редактор не открывается. Пока rebase или merge остановлен, `worktree commit` отказывает.
До обращения к runtime каждая команда отклоняет detached HEAD (остановленный rebase считается
своей веткой), базовую ветку и ветку `integration/*`. Для интерактивного rebase служебный каталог
Git по-прежнему должен быть доступен на запись: откройте его парой вызовов выше.

**Ссылки профиля скиллов.** Если brief внешнего worker-а закрепляет `skill_profile`, его adapter переключает ссылки `.claude/skills` и `.agents/skills` worktree на время работы worker-а. Adapter строит в основной копии каталог `.harness/.sandboxes/skill-sessions/<dispatch>/` и записывает исходные ссылки в его `state.json`. Отслеживаемой ссылке он ставит `skip-worktree` и направляет её на этот каталог, а отсутствующую ссылку создаёт, только если Git игнорирует путь. `git status` worktree остаётся чистым, а после выхода worker-а adapter восстанавливает ссылки. Не чините переключённую ссылку вручную. Если runtime остановлен или adapter упал, выполните `dispatch cancel --runtime-stopped` или recovery (`batch resume-stop`, `batch rewind`): обе команды восстанавливают ссылки по `state.json`. `dispatch publish` отказывает, если коммит batch меняет любую из этих ссылок.

**Пустой каталог после `worktree remove`.** Сессия, которая открыла запись в worktree парой `EnterWorktree` с `path` и `ExitWorktree` с `action: keep`, держит его путь в конфигурации песочницы до своего конца. Перед каждой командой песочница заново создаёт по этому пути пустой каталог как точку монтирования, поэтому каталог появляется снова после `worktree remove`, хотя git этот worktree уже не показывает. Кроме того, песочница создаёт маски относительно рабочего каталога сессии: после `cd` в `.harness/.sandboxes/worktrees/` или `.claude/worktrees/` там появляется каталог `.claude/` с `.cc-writes` и пустыми файлами вроде `settings.json`. Ни то, ни другое не worktree, и `git worktree prune` их не убирает. `harness health` называет такие каталоги отдельно и не выдаёт предупреждение. `harness cleanup --mode hard` удаляет каталог, в котором есть только каталоги и пустые файлы; каталог, который ещё монтирует живая сессия, остаётся, и причина указана в `skipped`. Запускайте очистку после конца этой сессии. Повторный `worktree create` с тем же путём работает поверх пустого каталога.

**Auto-gc и потерянный issue worktree.** `git commit` и `git fetch` запускают auto-gc, который чистит reflog всех worktree; в песочнице `.git/worktrees` доступен только на чтение, и gc падает с `cannot lock ref 'worktrees/<name>/HEAD'` после успешной команды. Git-команды coordinator и сессия агента (блок `env` в `.claude/settings.local.json`, который `harness update` добавляет, если файл не задаёт ни одну из этих переменных) передают `gc.auto=0` через `GIT_CONFIG_COUNT`, поэтому gc не запускается. Когда репозиторию нужна сборка мусора, выполните `git gc` в терминале вне песочницы. Если git больше не показывает issue worktree batch, `dispatch preflight` и self-report worker отказывают до работы роли: сообщение говорит, что worktree потерян и что его каталог отсутствует или пуст, а remedy — `git worktree prune && git worktree add <path> <branch>` вне песочницы и затем пара вызовов для права записи сессии.

**Восстановление после частичного сбоя.** Повторный `worktree create` восстанавливается сам, пока ветка указывает на базу. Для ручной команды: если `git worktree add -b` упал, а `git branch --list feature/issue-<ID>-<slug>` показывает ветку, значит ветка есть, а worktree нет. Не создавайте ветку заново и не удаляйте её. Выполните:

```bash
git worktree add .harness/.sandboxes/worktrees/issue-<ID>-<slug> feature/issue-<ID>-<slug>
```

Перед этой командой убедитесь, что ветка указывает на коммит `origin/<integration-branch>`: `git rev-parse feature/issue-<ID>-<slug> origin/<integration-branch>`. Если в ветке есть другие коммиты, остановитесь и сообщите о блокере. Затем подтвердите worktree командой `git worktree list`.

Перед запуском worker передайте выбранный абсолютный checkout как `--worktree` в `dispatch preflight` и `dispatch send`. Для пишущих ролей это должен быть зарегистрированный worktree задачи batch на ветке задачи, на неизменяемом стартовом SHA. Code-review сохраняет явный `--checkout`; QA и publish используют собственные границы coordinator. `send` проверяет выбор ещё раз и возвращает `worker_worktree` и `worker_snapshot_commit` для prompt запуска. Runtime должен поддерживать запуск в этом готовом checkout; одного `isolation: worktree` для такого подключения недостаточно. В Claude Code инструмент Agent не умеет запускать subagent в существующем checkout (он стартует в основном checkout, и `EnterWorktree` там отказывает). Для worker, у которого CWD равен worktree, используйте транспорт `external` с `.harness/adapters/claude_worker.py`: `dispatch send --adapter <main-repo>/.harness/adapters/claude_worker.py` запускает его в `worker_worktree`, а он запускает там headless `claude -p`: под runtime (brief с `execution`) на переднем плане на всё время работы worker, иначе отсоединённо. Subagent `in-process` работает через абсолютные пути и `git -C <worker_worktree>`; его self-report доказывает checkout, в котором он работает, но не его CWD. Worker сам проверяет и сообщает свой фактический канонический Git top-level, ветку и HEAD. Основной checkout на том же SHA всё равно остаётся неверным путём для пишущей роли. Адрес репозитория и состояния для coordinator и его CLI держите в основном checkout. Не сбрасывайте candidate ради устаревшего brief.

### Остановка (`references/error-stops.md`) { #error-stops }

Прочитайте этот раздел до вызова человека, если ошибка прервала работу coordinator. Общая картина
описана на странице [«Остановка и RCA»](../concepts/error-stops.md).

**Остановка** — любой вызов человека из-за ошибки: блок хука, непредвиденный отказ или
тупик без проанализированного пути. Обычные вопросы остановкой не считаются: неясное требование,
выбор решения или плановое подтверждение (approval, которого требует `approval_policy`, открытие
PR). Не считается ею и остановка, которую `SKILL.md` предписывает без ошибки, например открытый
блокер, а также маршрут восстановления из `recovery.md` или playbook, который продолжается без
человека. Это определение фазы «RCA phase — on an error stop» скилла `diagnosing-bugs`; если они
когда-нибудь разойдутся, действует определение фазы.

**До остановки** ошибка обрабатывается по её выводу:

1. **Строка `FMEA: <guid> (<title>)`**: примените `recovery` этой записи [каталога FMEA](../concepts/fmea.md) —
   это и есть напечатанный remedy, а `harness fmea show <title|id>` печатает запись, — и повторите
   упавший шаг. На одну ошибку делается не больше двух таких попыток восстановления; третье её
   появление — остановка. Источник предусматривает и поле `fmea` рядом с `reason_code`
   в JSON-ответе хука, но сейчас хуки его не возвращают: их remedy остаются подсказками. Dispatch
   воркера по-прежнему повторяется только по маршрутам и бюджетам, которые показывает
   `batch decision-packet`.
2. **Строки `FMEA:` нет:** у ошибки нет проанализированного восстановления. Не пробуйте её remedy:
   это сразу остановка, а remedy без строки `FMEA:` — только подсказка для человека и фазы RCA.
   Собственный промах, который вывод называет прямо (опечатка во флаге, команде или пути,
   пропущенный аргумент), ошибкой харнесса не считается: исправьте вызов и продолжайте.

**На остановке** позовите человека, сохраните остановленную работу для его решения и продолжайте,
не дожидаясь ответа:

1. При `approval_policy: auto` сначала запишите паузу (`auto-path.md`). Приостановленный batch и
   метку `status::*` остановленного тикета оставьте как есть: маршрут batch выбирает человек.
2. Запустите фазу RCA скилла `diagnosing-bugs` ([«Фаза RCA»](diagnosing-bugs.md#rca)). Она
   заканчивается строкой
   `RCA draft: <path>; bug ticket: <link | none: <reason>>. Continue with the next free ticket.`
   Баг-тикет или комментарий к его дубликату фаза публикует сама, без вопроса.
3. Одной строкой сообщите остановленный тикет, его batch, путь черновика и ссылку на баг-тикет: это
   и есть вызов человека. Затем возьмите следующий свободный тикет: выполните frontier-запрос из
   [`.harness/instructions/issue-tracker.md`](../agents/issue-tracker.md) → Wayfinding operations по родительскому эпику
   остановленного тикета и оставьте только тикеты `afk` + `pipeline::full`: тикет `pipeline::fast`
   идёт через `/fast-implement`. Первым берётся тикет в порядке самого запроса. На GitHub или GitLab
   назначьте его операцией Claim того же раздела. Запустите его с раздела «Route» `SKILL.md` со
   своим batch и worktree задачи.
   Приостановленный batch по-прежнему занимает место в `concurrency_budget`.
4. Остановитесь и сообщите путь черновика и причину, если у остановленного тикета нет
   родительского эпика, подходящих тикетов нет, `concurrency_budget` исчерпан или недоступен сам
   coordinator. При `concurrency_budget`, равном 1 (по умолчанию), приостановленный batch его
   исчерпывает.

Остановка не ослабляет других правил: PR по-прежнему требует явного подтверждения
разработчика, auto-merge запрещён, а любая другая запись в трекер по-прежнему ждёт явного «да»
разработчика; без вопроса пишется только баг-тикет фазы RCA или комментарий к дубликату.

## 3. Контракты

- **Вход:** AFK-тикет, установленная opt-in capability и явные одобрения разработчика.
- **Процесс:** coordinator проводит пять handoff, проверяет model self-report и liveness и принимает
  только доказанные отчёты.
- **Выход:** принятый candidate SHA, доказательства QA и предложение `/to-pull-requests`.

## 4. Архитектурная схема

![/implement: конвейер с гейтами](../diagrams/previews/implement-pipeline.workflow.png)

## Восстановление

`auto-report` наблюдает, `auto-decide` записывает `paused`. Ручные `resume-stop` и `rewind --to`
сохраняют исходную остановку и включают `manual_all` для всех следующих шагов, включая 429. С флагом
`--resume-auto` они возвращают batch на политику `auto` до следующей остановки, которая записывает
новое событие `pause`.
Если отчёт стадии заблокирован только сбоем инфраструктуры, а работа закончена, человек принимает его
решением `accept-conditional`. Стадия остаётся открытым условием, которое закрывает более поздний
независимый gate; до этого publish отказывает. Без структурного доказательства `resume-stop`
предлагает причину по осторожной эвристике текста blockers; решает по-прежнему человек.
Rewind не меняет историю Git, но исключает старые зависимые QA, review и risk из активной цепочки.
Счётчики сохраняются. Повторная работа developer тратит retry budget; перезапуск после
подтверждённого сбоя окружения тратит отдельный инфраструктурный бюджет.

Перед send coordinator проверяет явный каталог воркера через `--worktree`, а воркер подтверждает
фактические путь, ветку и HEAD через self-report. CLI coordinator остаётся привязан к основному
репозиторию и его состоянию. Сам coordinator никогда не делает `cd` в worktree, даже в виде
`cd <worktree> && …`: рабочий каталог shell сохраняется между командами, поэтому один такой вызов
переносит в worktree всю сессию. Файлы worktree читаются по абсолютным путям: `git -C <worktree> …`,
`rg <шаблон> <путь в worktree>` и инструменты чтения файлов. Если сессия всё же сместилась, верните
её в основной checkout до следующей команды.

Если runtime store удерживает batch (attention `operational-hold` или отказ, чей `REMEDY` называет
recovery), запустите `recovery status --batch <id> --json`, устраните причину, разрешите открытое
attention и выполните `recovery resume --batch <id>`. Recovery не перезапускает принятый этап и не
запускает воркера: продолжайте командой из поля `next`. Отказ `ambiguous-effect` ждёт решения
человека. После правки конфигурации перед следующим переходом выполните
`config validate --canonical --json`. Подробные ограничения задаёт раздел Operator recovery в
`.harness/orchestration/playbook.md`.

### Сбой запуска worker

Молчание, timeout или отсутствующий report не означают, что задача потеряла смысл. Прежде чем
предлагать восстановление или `batch abandon`, coordinator запускает read-only команды
`batch auto-report`, `batch decision-packet`, `dispatch status` и `ledger validate`.
`dispatch status` показывает для каждого dispatch оценку `startup`: состояние воркера (`absent`,
`reported`, `rejected-at-startup`, `stopped`, `live` или `unknown`), классификацию сбоя и то, что
осталось неизвестным. Capacity, rate-limit и service-unavailable классифицируются отдельно от
дефектов кода.

`dispatch send` проверяет флаги `--adapter-arg` по `dispatch --help` адаптера до передачи brief.
Поэтому неподдерживаемый флаг останавливает отправку, а dispatch остаётся одобренным и
неотправленным. `dispatch runtime-probe` проверяет app-server runtime на временном read-only thread
без инструментов: модель brief в `model/list`, поля `thread/start` и завершение одного turn. Ошибка
capacity после `thread/start` даёт классифицированный сбой, а не READY. Probe ничего не пишет в
ledger и не заменяет model self-report.

`batch resume-stop` перезапускает только воркера с известным исходом. Если `startup` показывает
`live` или `unknown`, команда отказывает: оператор останавливает воркера через runtime и повторяет её
с флагом `--runtime-stopped`. Для отклонённого self-report контракт прежний: одобрение человека
выводит dispatch из обращения, а ledger отклоняет его поздние записи. Если инфраструктурный бюджет
исчерпан, `resume-stop` отказывает, а batch остаётся на паузе до решения человека: ждать, исправить
запуск, изменить attention policy, выполнить `rewind` или отдельно решить `batch abandon`.
`dispatch cancel` отменяет только неотправленный dispatch, а `batch abandon` закрывает весь batch.
Brief, report, Context Package и аудит в обоих случаях остаются доказательствами.

## Обновление маршрута запуска и наблюдения

Поставляется пример `.harness/orchestration/adapters/claude_code.py`, его выбирают явно через
`--adapter`. Исполняемый файл runtime выбирается отдельно; пакет не превращает `codex` в адаптер.
Проверяются доступы родителя и, до работы над фичей, доступы инструментов самого воркера. Глобально
отключать sandbox не нужно; непригодный профиль не запускается повторно без подготовки окружения.

Консоль читает существующий поток локально, без дополнительных токенов и сообщений модели.
Receipt, процесс, exit code, ledger, сдача и приёмка отчёта показаны раздельно. У первого self-report
свой срок; восстановление разрешает только доказанный исход. `resume-stop --restart` позволяет одним
подтверждением человека одобрить неизменённого преемника. Операционный бюджет при этом сохраняется,
`manual_all` тоже, если человек не передал `--resume-auto`. Готовый исходный отчёт можно передать штатным report relay с аудитом, сохранив
`fail` и `not_run`. Причина retry architect приходит из `brief.retry_reason`; внешний
extra-prompt-file и ручная строка Retry reason больше не нужны.

## Источник

[SKILL.md](https://github.com/PVMalove/agent-harness-next/blob/master/skills/first-party/engineering/implement/SKILL.md)

## Смотрите также {#see-also}

- [Руководство «/implement»](../guides/implement.md): как запустить тикет по шагам и что ответить на запросы координатора.
- [Роль Coordinator](coordinator.md): кто принимает отчёты и ведёт batch.
- [Включение и конфигурация](../guides/orchestration/setup.md): как установить и включить `backend-orchestration`.
- [Политики](../getting-started/settings/orchestration/policies.md): режимы `approval_policy`, лимиты retry и автопилот.
- [Восстановление](../guides/orchestration/recovery.md): как продолжить batch после остановки или сбоя.
- [/to-pull-requests](to-pull-requests.md): открытие PR и закрытие тикета после merge.
