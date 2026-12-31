# Troubleshooting

Здесь собраны сообщения установщика, CLI и hooks: причина каждого и что делать.
Если сообщения нет в таблице, запустите [`harness health <repo>`](../reference/cli.md). Он показывает, что
именно не настроено, и часто сам печатает команду исправления. Ошибки `.harness/flows.json` и остановки своего
pipeline разобраны отдельно, в главе [«Диагностика flow»](flow/troubleshooting.md).

## Установка и обновление

Порядок обновления и флаги перезаписи описаны в [руководстве по обновлению](update.md).

| Сообщение (фрагмент) | Причина | Что делать |
| --- | --- | --- |
| `harness requires Python 3.12+` | Версия Python ниже поддерживаемой | Обновите Python: CLI и установщик не запускаются на старых версиях |
| `python: The term 'python' is not recognized` в PowerShell | В `PATH` нет `python` или `py` | Проверьте переменную `Path`, откройте новое окно терминала или вызовите интерпретатор полным путём |
| `not a Git repository: <path>` | `init`, `adopt` или `update` запущены на каталоге без Git | Выполните `git init` в целевом каталоге и повторите |
| `project harness already exists; use 'harness update <repo>'` | `init` запущен там, где снимок уже установлен | Запустите `harness update` |
| `project harness is missing; use 'harness init <repo>'` | `update` запущен там, где снимка нет | Запустите `harness init` |
| `selected skill names already exist; inspect them or use --replace-conflicts` | В проекте уже есть скиллы с теми же именами | Посмотрите список конфликтов. Если замена ожидаема, повторите с `--replace-conflicts` |
| `update aborted due to local skill changes (drift).` | У managed-файлов есть локальные правки | Изучите расхождения. Чтобы заменить снимок, используйте `--force-managed-files`, снимок и seed-файлы: `--force` |
| `discovery path already exists and is not managed: <path>` | На месте каталога скиллов лежит что-то постороннее | Для `init` уберите его вручную или используйте `adopt`. Для `adopt` повторите с `--replace-conflicts`, для `update` с `--force` или `--force-managed-files` |
| `install-global.py`: `[CONFLICT] ... (re-run with --replace-conflicts ...)` | Место профиля или симлинка занято | Повторите с `--replace-conflicts`: установщик сначала скопирует конфликтующие файлы в backup |
| `install-global.py`: `Failed to create symlink` | Нет прав на создание симлинка каталога | Включите режим разработчика в системе или запустите терминал с повышенными правами |

## Конфигурация проекта

| Сообщение (фрагмент) | Причина | Что делать |
| --- | --- | --- |
| `.harness/project.json has unknown field(s): <name>` | Поле вне строгого контракта схемы | Удалите поле или добавьте его сразу в схему, шаблон и валидатор. Если добавить только в одно место, контракт разойдётся |
| `.harness/project.json tracker has unknown field(s): <name>` | Поле внутри `tracker` вне контракта | В `tracker` допустимы только `type`, `host` и `project` |

Допустимые поля верхнего уровня: `$schema`, `language`, `base_branch`, `branch_pattern`, `qa_gate_commands`, `pr_checklist`, `shell`,
`tracker`, `ci_required_checks`, `test_paths`, `test_runner`, `test_author`, `hook_policy`, `story_points`,
`memory`, `memory_policy`, `release`, `standards_rag`, `quality_metrics`.
Каждое описано в справочнике [project.json](../getting-started/settings/project.md).

Не записывайте в конфигурацию сертификаты, прокси и [учётные данные](../getting-started/settings/secrets.md). Они остаются в личной конфигурации
CLI трекера.

## Hooks и оркестрация

Если hook остановил нужное вам действие, а в его сообщении есть код запроса, человек может разрешить это
действие один раз. Где ответить, зависит от сессии:

- **Обычная сессия.** Выполните в своём терминале [`harness allow <код>`](commands.md#allow), затем агент повторит
  действие. Разрешение действует 10 минут. Claude Code может задать вопрос и прямо в сессии.
- **Worker оркестрации.** Запрос появляется в [веб-консоли](../demo/index.md) среди ожидающих решений: разрешите
  или отклоните его там. Worker ждёт ответа до 5 минут. Команда `harness allow <код>` тоже подходит.

Агент ответить на запрос вместо вас не может.

| Сообщение (фрагмент) | Причина | Что делать |
| --- | --- | --- |
| `Zero Direct Commits: push с целевым рефом '<ref>' запрещён` | Команда обновляет защищённую ветку | Работайте в issue-ветке и пушьте её. Защищённые ветки обновляет человек через мерж |
| `Zero Direct Commits: push с '<флаг>' может обновить защищённую ветку` | `--all`, `--mirror` или шаблон в refspec обновляют сразу много веток | Назовите в команде одну целевую ветку |
| `Zero Direct Commits: git не ответил, ветку коммита или push проверить нельзя` | Hook не смог узнать текущую ветку: git не ответил или каталог команды неизвестен | Повторите `git commit` или `git push` отдельной простой командой из каталога задачи |
| `правка меняет ключ hook_policy в .harness/project.json` или то же про `quality_metrics.mutation` | Агент пытается изменить [политику hooks](../reference/hooks.md) или мутационного QA | Политику меняет человек. Агент может править файл, если не меняет эти ключи |
| `настройки ИИ, Git и каталоги hooks агент не правит: <путь>` | Попытка записи в настройки AI-клиента, Git или в каталоги hooks | Эти файлы меняет человек: от их содержимого зависит, что вообще блокируется |
| `this repository is in the file-ledger epoch` | Проект ещё не переведён на runtime store, а команде нужен новый epoch | Один раз выполните `harness-runtime migrate` по [руководству миграции](upgrade-2-0.md) и повторите команду |
| `this repository has no orchestration state, and the coordinator does not create a file ledger` | У нового проекта ещё нет runtime store | Один раз выполните `harness-runtime init` с approval человека по [руководству миграции](upgrade-2-0.md), запустите `serve` и повторите команду |
| `[internal-error] hooks: guard.py завершился с кодом …` или `Python 3.9+ не найден` на любом действии | Ядро hooks повреждено либо в `PATH` нет Python 3.9+ | Человек выполняет `harness update <repo>` в своём терминале: команда вернёт недостающие файлы. Изменённый файл заменяет `--force-seed-file <путь>`, прежние байты останутся в `.harness/.sandboxes/seed-backups/`. Затем перезапустите сессию ИИ |
| `hooks отвечают неверно: <ИИ> (…)` в `harness health` | Настройки на месте, но hook не остановил опасную команду или остановил обычную | Человек выполняет `harness update <repo>` в своём терминале и перезапускает сессию ИИ |
| `ещё ни разу не запускались: <ИИ>` в `harness health` | В журнале нет ни одного решения для этого ИИ: в проекте им не пользовались или он не доверяет каталогу проекта | Если вы в нём работаете, [подтвердите доверие](../runtime-discovery.md) и начните новую сессию |
| `ledger validate` находит расхождение аудиторской цепочки | Состояние правили в обход CLI или цепочка повреждена | Не редактируйте `.harness/orchestration/state/` вручную. Прочитайте отчёт и выберите [маршрут восстановления](orchestration/recovery.md) |

Ни один профиль hooks не блокирует команды восстановления: `ledger lock-status`, `qa clear-stale-lease`,
`batch rewind`, `dispatch cancel` и `ledger release-lock --force`. Иначе из отказа не выбраться.
`ledger release-lock --force` при этом по-прежнему требует approval человека.

## health как первый шаг

`harness health <repo>` без флагов ничего не меняет и показывает проверки файлов, каталогов,
окружения и графа проекта.

- `--fix` создаёт отсутствующие каталоги `.harness/`, пересобирает устаревший реестр скиллов, каталоги
  [профилей скиллов](../getting-started/settings/skill-profiles.md) и индекс стандартов, а также дополняет
  настройки hooks блоком test-author. Системные настройки и worktree он не меняет.
- `--online` добавляет проверки трекера: авторизацию CLI, доступность remote, права и метки. Вместе с `--fix`
  он создаёт недостающие метки.
- `--json` печатает машиночитаемый отчёт для скриптов.

Каждая строка помечена как `ok`, `warn`, `fail` или `skipped`. Для `fail` команда печатает причину и
команду исправления. Группа «Оркестрация» появляется, только если установлена
`backend-orchestration`.

## Смотрите также {#see-also}

- [Полезные команды](commands.md): проверка, восстановление и очистка одной командой.
- [CLI и конфигурация](../reference/cli.md): флаги `health` и `update` и коды выхода.
- [Карта hooks](../hooks/index.md): страница каждого hook с текстом отказа и причиной.
- [Диагностика и состояние](orchestration/operations.md): проверки runtime, store и зависших dispatch.
- [Восстановление](orchestration/recovery.md): что делать с остановленным batch.
- [Каталог FMEA](../concepts/fmea.md): какие ошибки агент устраняет сам.
