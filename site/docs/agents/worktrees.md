# Параллельная работа: git worktree { #parallel-work-git-worktrees }

Руководство описывает параллельные worktree, которыми управляет пользователь, и worktree задачи, который coordinator готовит перед `batch create`. Протокол coordinator описан в `.harness/orchestration/playbook.md`.

Чтобы вести несколько feature-веток одновременно и не допускать, чтобы грязное рабочее дерево одной сессии мешало другой, используйте нативные инструменты Claude Code `EnterWorktree` / `ExitWorktree`, а не ручной `git worktree add` с отдельным терминальным мультиплексором. Если установлен `tmux`, `EnterWorktree` сам подключает к worktree сессию `tmux`, а `ExitWorktree` управляет её жизненным циклом (`keep` оставляет её работать, `remove` завершает), и настраивать ничего не нужно. Если `tmux` нет (например, в WSL без полноценного дистрибутива Linux), `EnterWorktree` даёт ту же изоляцию без него.

## Когда использовать { #when-to-use-it }

Только по явной просьбе разработчика или этого документа. Для обычной задачи в одной ветке worktree не нужен: её покрывает обычный поток «ветка задачи + PR» из [git-workflow.md](git-workflow.md). Worktree нужен, когда разработчик хочет вести (или поручить агенту) больше одной задачи параллельно, чтобы у каждой был собственный рабочий каталог и ветка, а не общие.

Чтобы subagent, запущенный через инструмент `Agent`, работал над независимой задачей параллельно, передайте в вызов `isolation: "worktree"` вместо ручного создания worktree: механизм тот же, но ограничен этим subagent.

## Соглашения { #conventions }

Пять обязательных пунктов ниже — «Сессия, которая лишь готовит worktree…», «Не меняйте конфигурацию инструментов…», «Внутри сессии worktree git запускается…», «Право записи в git-метаданные…» и «Всё остальное из git-workflow.md…» — поставляются как runtime rule `.claude/rules/worktree-conventions.md` (источник `harness/project/rules/worktree-conventions.md`). Claude Code загружает его автоматически, Codex читает по указателю из раздела Runtime в `AGENTS.md`. В установленном `.harness/instructions/worktrees.md` вместо них стоит пункт-указатель, а о Git внутри сессии worktree есть ещё отдельный пункт с примерами команд.

- **Правило имени ветки действует и здесь.** Параметр `name` в `EnterWorktree` задаёт имя новой ветки, но копируется не дословно: runtime добавляет префикс и заменяет `/`, так что `feature/issue-366-checkout-quote` превращается в `worktree-feature+issue-366-checkout-quote`. Такое имя не удовлетворяет `branch_pattern` из [`.harness/project.json`](../getting-started/settings/project.md) (см. [git-workflow.md](git-workflow.md#2-workflow-sequence)). Проверьте имя ветки, которую создал инструмент, и переименуйте её до первого коммита. Для задач не оставляйте случайное имя по умолчанию.
- **Сессия, которая лишь готовит worktree для другого исполнителя, в него не входит.** `EnterWorktree` предназначен для сессии, которая сама работает в этой ветке. Сессия coordinator, управляющая [`coordinator.py`](../skills/coordinator.md), к таким не относится: её состояние лежит в `.harness/orchestration/state/` относительно корня репозитория, который она передаёт как `--repo`. Если войти в worktree, состояние раздвоится, а batch станет невидим из корня. Такая сессия создаёт дерево командой `worktree create` (см. [процедуру worktree задачи](../skills/implement.md#issue-worktree)), остаётся в основном checkout и передаёт batch только путь. Единственное исключение — пара вызовов, которая открывает запись (см. «Право записи сессии» в [процедуре worktree задачи](../skills/implement.md#issue-worktree)): `EnterWorktree` с `path`, затем `ExitWorktree` с `action: keep`. Пара возвращает сессию в основной checkout до следующей команды coordinator.
- **Не меняйте конфигурацию инструментов ради worktree.** Правка `.claude/settings.local.json` (в том числе `worktree.baseRef`) ради одной задачи меняет проект для всех последующих сессий. Если базовая ссылка по умолчанию не подходит задаче, создайте дерево явно от нужной ссылки.
- **Базовая ссылка.** Новое worktree для дочерней задачи создаётся от записанной в эпике `origin/<integration-branch>`; задача без эпика использует `origin/<base_branch>` из `.harness/project.json`. Текущий локальный `HEAD` берите, только если задача этого требует (настройка `worktree.baseRef`).
- **Всё остальное из [git-workflow.md](git-workflow.md) действует и внутри worktree:** TDD, [`qa-gate`](../skills/qa-gate.md) перед открытием PR, подтверждение перед PR, запрет на merge. Worktree меняет только то, *где* идёт работа, но не процесс.
- **Очистка.** Когда задача в worktree готова и её PR слит (или задача заброшена), выйдите через `ExitWorktree`. `remove` выбирайте для завершённой или заброшенной задачи, `keep` только если разработчик хочет вернуться к ней позже. Не оставляйте worktree копиться в `.claude/worktrees/`.
- **Управляемые worktree harness.** Checkout задач, которыми владеют coordinator и CLI, создавайте в `.harness/.sandboxes/worktrees/` основного checkout. Устаревшие чистые worktree показывает `harness cleanup <repo> --mode hard`; `--apply --confirm HARD` удаляет подходящие каталоги и их локальные ветки. Под очистку подпадают и worktree на ветках `integration/*`, и чистые worktree с отсоединённым HEAD (например, для code review), если их коммиты уже в `origin`; у отсоединённых worktree нет ветки, которую можно удалить. Worktree из ledger, грязные, текущие и с неотправленными коммитами остаются на месте. Удалённые ветки остаются.
- **Внутри сессии worktree git запускается простой одиночной командой из каталога worktree.** Сессия, изолированная в worktree (`EnterWorktree` в Claude Code или воркер, запущенный там), получает только git-команды, которые она может проверить: без `cd <путь> && git …`, без `git -C <путь>`, без `$VAR`, `$(…)` и pipe вокруг git, без цепочки из нескольких git-команд в одном вызове. Иначе Claude Code отклоняет команду с сообщением «names git in a form too complex» или «redirects git to the shared checkout via -C». Каждый шаг — отдельный вызов: `git add <пути>`, затем `git commit -m "<сообщение>"`, затем `git push origin <ветка>`. Coordinator в основном checkout по-прежнему использует `git -C <абсолютный путь worktree>` и не делает `cd` в worktree.
- **Право записи в git-метаданные открывается до первого коммита.** Песочница видит `.git/worktrees/<имя>` только на чтение (`index.lock: Read-only file system`), пока сессия не откроет доступ: в Claude Code вызовите `EnterWorktree` с `path=<worktree>`; coordinator, который остаётся в основном checkout, сразу после этого вызывает `ExitWorktree` с `action: keep`. Не создавайте worktree сырым `git worktree add` из песочницы: `coordinator.py worktree create` выполняет Git через `harness-runtime` вне песочницы.

## Профиль скиллов в пользовательском worktree { #user-worktree-skill-profile }

Если в [профилях скиллов](../getting-started/settings/skill-profiles.md) проекта задан `interactive`, ссылки
обнаружения основного checkout ведут на этот профиль. Пользовательский worktree получает тот же профиль только
по команде, при старте сессии её никто не запускает:

```bash
harness worktree-skills <repo> <worktree>           # применить профиль interactive
harness worktree-skills <repo> <worktree> --clear   # вернуть исходные ссылки
```

- Worktree должен числиться в `git worktree list` репозитория `<repo>`, иначе команда отказывает.
- Команда направляет `.claude/skills` и `.agents/skills` на `<repo>/.harness/skill-profiles/<interactive>`. На
  отслеживаемую ссылку она ставит `skip-worktree`, а отсутствующую создаёт, только если Git игнорирует этот
  путь, поэтому `git status` остаётся чистым. Повторный запуск ничего не меняет.
- Перед rebase или checkout, который меняет эти ссылки, выполните команду с `--clear`. Она возвращает исходные
  цели ссылок и флаги индекса, записанные в git-каталоге worktree.
- Если `interactive` не задан, команда сообщает об этом, завершается с кодом 0 и оставляет ссылки как есть.
- Профиль сокращает стартовый контекст, а не доступ: агент по-прежнему может прочитать любой `SKILL.md`.

## Worktree задачи для coordinator { #coordinator-issue-worktree }

Процедурой worktree задачи владеет coordinator (`/implement`): `worktree create`,
`harness worktree-venv`, право записи сессии, auto-gc, восстановление после частичного сбоя и выбор
checkout для worker. Её источник для агентов — `.harness/skills/implement/references/issue-worktree.md`
(ставится с `engineering-suite`), перевод — в [описании скилла implement](../skills/implement.md#issue-worktree).
Два отказа этой процедуры имеют записи [каталога FMEA](../concepts/fmea.md):
`worktree-not-registered` (путь не числится в `git worktree list`: сообщение называет команду
регистрации) и `worktree-lost` (каталог worktree исчез во время dispatch: сообщение называет
команду восстановления).

## Окружение worker checkout { #worker-checkout-environment }

Worker готовит issue worktree, не меняя окружение основного checkout:

- **Python-проверки** (`make lint` и pytest-команды brief): coordinator один раз выполняет `harness worktree-venv <repo> <worktree>`. Checkout worktree, rebase или merge дают `pyproject.toml` и `uv.lock` новый mtime без изменения содержимого; из-за этого связанный venv не синхронизируют заново и mtime файлов не сдвигают. В репозитории harness `make` вызывает `scripts/sync_dev_venv.py` вместо `uv sync`: для связанного venv он сравнивает оба файла с основным checkout. Если файлы совпадают, синхронизация не нужна. Если они различаются, скрипт удаляет ссылку и создаёт на её месте собственный venv этого worktree по его lock-файлам, а venv основного checkout не меняется.
- **Браузерные e2e (Playwright):** в песочнице домашний кэш (`~/.cache/ms-playwright`) доступен только на чтение, и `playwright install` там падает. Задайте `PLAYWRIGHT_BROWSERS_PATH` в `.harness/.sandboxes/cache/ms-playwright` основного checkout; для `npm ci` `~/.npm` тоже только для чтения, поэтому передайте `npm_config_cache=<main>/.harness/.sandboxes/cache/npm`. Собирайте фронтенд перед каждым прогоном e2e: спека на старой сборке показывает старые падения. В репозитории harness `npm run test:e2e` в `harness/console/frontend` делает всё это сам: собирает `dist`, выбирает каталог браузеров, ставит Chromium (без действий, если он уже есть) и запускает Playwright с аргументами после `--`.
- **Сеть для первой установки:** `registry.npmjs.org` для `npm ci`; `cdn.playwright.dev` и `storage.googleapis.com` (Chrome for Testing) для Chromium. Добавьте их в разрешённые домены песочницы для этой команды. Без них worker отмечает e2e-проверку как `not_run` и называет заблокированный хост.

## Профиль ресурсов в worktree { #worktree-resource-profile }

Профиль ресурсов из `profiles` файла `.harness/flows.json` main checkout можно вручную применить к
зарегистрированному worktree, чтобы агент в нём находил только выбранные скиллы, rules и agents.
Ни `git worktree add`, ни Git-хуки, ни SessionStart профиль сами не применяют: worktree без команды
остаётся с полным набором. Исключение — этап [flow](../guides/custom-flows.md): перед запуском worker
coordinator сам применяет закреплённый за этапом профиль, а если у этапа профиля нет, снимает прежний.

```bash
harness worktree-profile <repo> <worktree> --profile <имя>   # применить или сменить профиль
harness worktree-profile <repo> <worktree> --reset           # вернуть полный набор
harness worktree-profile <repo> <worktree> --recover         # завершить прерванное переключение
```

- **Отдельные ссылки.** Каждый ресурс профиля получает свою управляемую ссылку: скилл — в
  `.claude/skills` (Claude Code) и `.agents/skills` (Codex), rule — в `.claude/rules`, agent — в
  `.claude/agents`. Codex не читает `.claude/agents`, поэтому agent-ресурсы видит только Claude
  Code. Все четыре корня становятся обычными каталогами, поэтому явно пустой профиль
  (`"resources": []`) оставляет их пустыми: команда не создаёт ссылок на полный набор.
- **Неизменяемый снимок.** Ссылки ведут не на источник, а в снимок ресурсов профиля в
  `.harness/.sandboxes/resource-snapshots/<id>/` main checkout. Снимок доступен только для чтения,
  хранит `provenance.json` с источником и SHA-256 каждого файла, а для Git-источника ещё и файлы
  лицензии корня репозитория. Правка источника не меняет то, что видит агент: новый снимок появится
  только при повторном `--profile`. Перед запуском worker проверяет снимок: удалённый или изменённый
  файл, пропавший снимок или ссылка мимо записанной цели останавливают запуск. Повторный `--profile`
  восстанавливает снимок из тех же байтов.
- **Очистка снимков.** `harness resource-snapshots <repo> --prune` удаляет только снимки, которые не
  удерживает ни применённый профиль, ни журнал прерванного переключения, ни закрепление запуска.
- **Ограничение Claude Code.** Что Claude Code находит при каталоге-корне, не проверено.
  Проверка на Claude Code 2.1.332 показала: если в linked worktree нет
  `.claude/skills`, Claude Code находит полный набор скиллов main checkout через Git. Случай, когда
  `.claude/skills` — существующий пустой каталог или каталог с отдельными ссылками, не проверялся,
  поэтому `harness health` по-прежнему считает изоляцию профиля для Claude Code негарантированной.
  Для Codex та же проверка подтвердила, что он берёт скиллы из
  `.agents/skills` самого worktree.
- **Чужие записи не трогаются.** Команда удаляет и создаёт только ссылки, перечисленные в её
  manifest в git-каталоге worktree. Файл или ссылка пользователя с именем будущей ссылки, чужая
  ссылка-корень или путь, который Git не игнорирует, останавливают команду до первой записи.
- **Сброс.** `--reset` удаляет управляемые ссылки и возвращает каждому корню исходное состояние:
  ссылка `../.harness/skills` возвращается, созданный командой пустой каталог удаляется, каталог
  с записями пользователя остаётся. Если в корне, который был ссылкой, лежат записи пользователя,
  сброс отказывает и просит их перенести.
- **Переключение под блокировкой.** Пока команда переключает профиль, запуск worker в этом
  worktree отказывает. Прерванное переключение оставляет журнал: следующий запуск команды на том же
  хосте сам доводит worktree до прежнего или нового профиля, а журнал другого хоста требует явного
  `--recover`. Worker с журналом в worktree тоже не стартует и называет `--recover`.
- **Совместимость.** `worktree-profile` и `worktree-skills` взаимно отказывают: сначала снимите
  один профиль (`--reset` или `--clear`), затем применяйте другой. Worker с ролевым профилем
  скиллов из brief не стартует в worktree с применённым профилем ресурсов.
- **Установка и обновление.** `harness init`, `adopt` и `update` в worktree с профилем не трогают
  корни `.claude/skills` и `.agents/skills` и не меняют `.harness/flows.json`. Команда отказывает до
  первой записи, если переключение профиля прервано (сначала `--recover`), manifest не читается или
  путь установки совпадает с управляемой ссылкой профиля: иначе запись прошла бы сквозь ссылку в файл
  main checkout. В последнем случае выполните `--reset`, повторите команду и снова примените профиль.
  `harness update` main checkout корни linked worktree не трогает; если он удалил источник ресурса,
  `harness health` в worktree покажет повреждённый профиль.
- **Диагностика.** Проверка `files.worktree_profile` в `harness health` различает четыре случая:
  `skipped` — профиль не применён и runtime находит полный набор; `ok` — профиль исправен; `warn` —
  в корнях профиля есть записи пользователя, которые агент видит вместе с профилем; `fail` — профиль
  повреждён (команда повторного применения в исправлении), переключение прервано (`--recover`) или
  manifest не читается. При применённом профиле проверка перечисляет внешние корни discovery
  (`~/.claude/skills`, `~/.agents/skills`, `~/.gemini/config/skills`) с отметкой, есть ли они:
  профиль их не фильтрует и не изолирует runtime. В worktree с профилем `files.discovery_links` не
  требует ссылок на полный набор.

Не переключайте профиль, пока в worktree работает worker. Профиль сокращает то, что агент находит
при discovery; это не песочница и не ограничение доступа к файловой системе, сети или глобальным
ресурсам runtime.

## Смотрите также {#see-also}

- [Worktrees](../concepts/worktrees.md): когда нужна вторая рабочая копия репозитория.
- [Роль Coordinator](../skills/coordinator.md): кто ведёт batch и принимает отчёты ролей.
- [check-worktree-branch-name](../hooks/check-worktree-branch-name.md): проверка имени ветки в новом worktree.
- [Git workflow](git-workflow.md): ветки, коммиты, шаблон тела PR и закрытие тикета.
- [Профили скиллов](../getting-started/settings/skill-profiles.md): как задать набор скиллов для проекта и для роли.
- [CLI](../reference/cli.md): все команды `harness` и их флаги.
