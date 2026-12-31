# check-branch-name

## 1. Название и локализация
- **Английское название:** check-branch-name (PreToolUse Hook)
- **Русский перевод / Суть:**

```text
Проверка имени новой ветки и существования связанной задачи (принцип "Issue First") перед созданием ветки.
```
## 2. Полное описание
Хук `PreToolUse(Bash)` не даёт агенту создать ветку без задачи в [трекере](../agents/issue-tracker.md). Хук разбирает команду общим shell-парсером `shell_parser.py` и ищет вызов `git checkout` с `-b` или `-B` либо `git switch` с `-c`, `-C`, `--create` или `--force-create`, в том числе после глобальных опций git (`git --no-pager checkout -b …`). Если команда создаёт несколько веток, хук проверяет каждую. `git -C <путь>` он проверяет, только если путь ведёт в репозиторий проекта или его worktree: у другого репозитория свои имена веток. Он смотрит только на аргументы самого вызова git: опция следующей команды (`git checkout --ours a.py && grep -c x a.py`) и текст в кавычках или в heredoc, который не исполняет оболочка, ветку не создают. Если такой вызов есть, хук делает следующее:
1. Берёт из команды имя новой ветки.
2. Сверяет имя с регулярным выражением `branch_pattern` из [`.harness/project.json`](../getting-started/settings/project.md) (по умолчанию `^feature/issue-[0-9]+-.+`). Если имя не подходит, хук блокирует команду. Исключение — release-ветка `release/X.Y` линии `X.Y` (`release/<число>.<число>`): это не issue-ветка, поэтому хук пропускает её без `branch_pattern` и без запроса к трекеру.
3. Если имя подходит, хук берёт из него первое число: это ID задачи.
4. Хук передаёт ID в `tracker_issue.py`, так он проверяет принцип "Issue First". `tracker_issue.py` определяет трекер и проект резолвером трекера проекта (`.harness/health/project_tracker.py`): берёт поле `tracker` из `.harness/project.json`, а без него URL `origin` с портом и подгруппами. Issue он запрашивает с явным адресом: `gh issue view <ID> -R <хост>/<проект>` или `glab issue view <ID> -R https://<хост>/<проект>`. Проверку он пропускает, если трекер локальный, путь проекта неизвестен, пакета `.harness/health` нет или `gh`/`glab` не установлен.
5. Если проверка не прошла, хук прерывает команду и называет причину: issue не найдена (её нужно завести через `gh issue create`/`glab issue create`, [`/to-tickets`](../skills/to-tickets.md) или [`/publish-epic`](../skills/publish-epic.md)), в проекте отключены issues, CLI не авторизован на хосте трекера или проект недоступен.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента `Bash` через stdin; хук читает поле `tool_input.command`.
- **Выход (Output/Report):** код `0`, если проверка прошла. Код `2` и причина в `stderr`, если имя ветки нарушает соглашение или задачу не удалось подтвердить: issue не найдена, issues отключены, нет авторизации, проект недоступен, CLI не ответил за 10 с или завершился с нераспознанной ошибкой. Если Python 3.9+ не найден или рядом нет целого `shell_parser.py`, хук тоже возвращает код `2`. Команду, которую парсер не разобрал (незакрытая кавычка), хук пропускает.
## Источник

[branch_names.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/branch_names.py), [tracker_issue.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/tracker_issue.py)

## Смотрите также {#see-also}

- [project.json](../getting-started/settings/project.md): поля `branch_pattern` и `tracker`.
- [Трекер задач](../agents/issue-tracker.md): как завести задачу в GitHub, GitLab или локальном трекере.
- [/to-tickets](../skills/to-tickets.md): как получить тикеты с нужными номерами.
- [Git workflow](../agents/git-workflow.md): от какой ветки создавать ветку задачи.
- [check-worktree-branch-name](check-worktree-branch-name.md): та же проверка для `EnterWorktree`.
