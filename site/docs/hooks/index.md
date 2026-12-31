# Карта hooks

Правила hooks Harness Next: что перехватывает каждый хук, какой контракт у входа и выхода и где лежит исходник.
Каждый управляемый hook отвечает единым JSON-вердиктом ([hook-response](hook-response.md)) и подчиняется профилю
политики проекта; критические guards профилем не отключаются. Остановленное действие человек может
[разрешить один раз](../concepts/hooks.md#_4). Окончательны только отказы `block-direct-master`,
`block-pr-merge`, `protect-hook-policy` (кроме списка серверов MCP) и отказ `protect-secrets` отправить
секрет.

## Git и ветки

| Hook | Событие | Назначение |
| --- | --- | --- |
| [block-dangerous-git](block-dangerous-git.md) | `PreToolUse(Bash)` | Блокировка разрушительных Git-команд. |
| [block-direct-master](block-direct-master.md) | `PreToolUse(Bash)`, Git-hooks | Запрет прямых коммитов и пушей в защищённые ветки (`master`, `main`, `base_branch`, `integration/*`, `release/*`). |
| [block-pr-merge](block-pr-merge.md) | `PreToolUse(Bash)` | Запрет автослияния PR/MR: merge выполняет человек. |
| [call-guard](call-guard.md) | вызов `git`, `gh`, `glab` в скрипте ИИ | Те же запреты для скриптов: слияние, публикация, push в обход hooks. |
| [block-public-attribution](block-public-attribution.md) | `PreToolUse(Bash)` | Блокировка AI-атрибуции в публичных Git-метаданных. |
| [check-branch-name](check-branch-name.md) | `PreToolUse(Bash)` | Проверка имени новой ветки и существования связанной задачи (Issue First). |
| [check-worktree-branch-name](check-worktree-branch-name.md) | `PreToolUse(EnterWorktree)` | То же для ветки, создаваемой вместе с worktree. |

## Файлы, секреты и окружение

| Hook | Событие | Назначение |
| --- | --- | --- |
| [protect-files](protect-files.md) | `PreToolUse` (Bash, инструменты файлов, MCP) | Действие не меняет файлы вне проекта и не удаляет checkout, `.git` и чужой worktree. |
| [protect-secrets](protect-secrets.md) | `PreToolUse` (Bash, инструменты файлов, чтения и страниц, MCP), Git-hook `pre-commit` | Ключи не попадают в переписку и в коммит, не уходят в сеть и не пропадают. |
| [check-prompt-secrets](check-prompt-secrets.md) | `UserPromptSubmit` | Предупреждение о ключе или пароле в запросе человека. |
| [block-dangerous-commands](block-dangerous-commands.md) | `PreToolUse(Bash)`, MCP | Остановка команд, которые не отменить через Git: система, код из сети, публикация, инфраструктура, базы, ИИ без ограничений. |

## QA и проверки

| Hook | Событие | Назначение |
| --- | --- | --- |
| [require-qa-gate](require-qa-gate.md) | `PreToolUse(Bash)` | Блокировка создания PR/MR без успешного QA. |
| [record-qa-gate-pass](record-qa-gate-pass.md) | вызывается скиллом | Фиксация успешного прохождения QA gate для текущего состояния. |
| [mark-qa-gate-passed](mark-qa-gate-passed.md) | `PostToolUse(Bash)` | Маркировка прохождения QA-гейта после последней команды `qa_gate_commands`. |
| [check-edited-file](check-edited-file.md) | `PostToolUse` (Bash и инструменты файлов) | Предупреждение о файле, который после правки не разбирается. |
| [require-bounded-check](require-bounded-check.md) | `PreToolUse(Bash)` | Ограниченный вывод полного тестового прогона через обёртку `test_summary.py`. |
| [targeted-check-reminder](targeted-check-reminder.md) | `PreToolUse(Write/Edit)`, `Stop`, `SubagentStop` | Напоминание в конце хода роли отчитать targeted-проверки brief. |
| [run-test](run-test.md) | скрипт, не hook | Изолированный запуск одного выбранного теста в bubblewrap. |
| [runtime-autostart](../guides/orchestration/operations.md#runtime-autostart) | `PreToolUse(Bash)`, `Stop`, `SubagentStop` | Только Claude Code: запуск `harness-runtime serve` перед командой coordinator и освобождение в конце хода (ADR 0031). |

## Политика и рискованные пути

| Hook | Событие | Назначение |
| --- | --- | --- |
| [protect-hook-policy](protect-hook-policy.md) | `PreToolUse` (Bash и инструменты файлов), `PostToolUse(Bash)` | Защита настроек и hooks каждого ИИ, Git-hooks, списка серверов MCP, ключей `hook_policy` и `quality_metrics.mutation` и файла `.harness/mutation-waivers.json`. |
| [block-scratch-outside-docs-tasks](block-scratch-outside-docs-tasks.md) | `PreToolUse(Write/Edit)` | Черновики задач пишутся только в `docs/tasks/` внутри проекта. |
| [impact-first-touch](impact-first-touch.md) | `PreToolUse(Write/Edit)` | Предупреждение о первом касании рискованного пути в операции. |
| [sensitive-path-recheck](sensitive-path-recheck.md) | `PreToolUse(Write/Edit)`, профиль `strict` | Предупреждение о каждой новой правке чувствительного пути. |

## Test-author

| Hook | Событие | Назначение |
| --- | --- | --- |
| [test-author-guard](test-author-guard.md) | `PreToolUse` (подключён frontmatter агента) | Защитный hook субагента test-author: ровно три вида разрешённых вызовов. |
| [test-author-preflight](test-author-preflight.md) | скрипт, не hook | Проверка, что test-author можно включить без потери защиты. |

## Служебные

| Документ | Тип | Назначение |
| --- | --- | --- |
| [hook-response](hook-response.md) | ядро | Единый вход `guard.sh`: таблица правил, адаптер каждого ИИ, JSON-вердикт и профиль политики. |
| [install-and-update](install-and-update.md) | установка | Слияние управляемых записей в настройках каждого ИИ, проверки `hooks.policy` и `hooks.activity`. |
| [session-start](call-guard.md) | `SessionStart` | Только Claude Code: обёртки `git`, `gh` и `glab` в `PATH` сессии. |
| [session-context](session-context.md) | `SessionStart`, `SubagentStart`, `PreCompact` | Памятка модели о ветке, тикете и запретах, открытые ошибки после сжатия контекста, сообщение человеку о пробелах защиты. |
| [count-skill-usage](count-skill-usage.md) | `PreToolUse(Skill)` | Учёт вызовов скиллов, best-effort, никогда не блокирует. |

## Связанные документы

- Навыки и роли конвейера: [карта навыков](../skills/index.md)
- Агенты и руководства: [карта агентов](../agents/index.md)
- Справочник по hooks: [reference/hooks](../reference/hooks.md)
