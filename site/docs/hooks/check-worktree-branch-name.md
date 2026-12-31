# check-worktree-branch-name

## 1. Название и локализация
- **Английское название:** PreToolUse: Check Worktree Branch Name
- **Русский перевод / Суть:**

```text
Проверка имени ветки worktree перед её созданием: соглашение об именах проекта и наличие задачи в трекере.
```
## 2. Полное описание
Хук `check-worktree-branch-name` срабатывает перед вызовом инструмента `EnterWorktree` (событие PreToolUse) и проверяет имя ветки, которую инструмент создаст, по тем же правилам "Issue First" и `branch_pattern`, что и [check-branch-name](check-branch-name.md). Такой инструмент есть только в Claude Code, поэтому в остальных ИИ хук не срабатывает. Ветку, которую создаёт команда `git worktree add -b`, не проверяет ни один из этих двух хуков: имя для неё выбирайте по `branch_pattern` сами (см. [Worktrees](../concepts/worktrees.md)).

Как хук решает:
1. Хук читает JSON вызова из stdin и берёт из него поле `name`.
2. Если имя не задано (например, агент входит в существующий worktree по пути), хук ничего не проверяет.
3. Если имя задано, хук сверяет его с регулярным выражением `branch_pattern` из [`.harness/project.json`](../getting-started/settings/project.md) (по умолчанию `^feature/issue-[0-9]+-.+`). Если имя не подходит, хук блокирует вызов. Исключение — release-ветка `release/X.Y` линии `X.Y` (`release/<число>.<число>`): хук пропускает её без `branch_pattern` и без запроса к трекеру.
4. Если имя подходит, хук берёт из него номер issue: первую последовательность цифр.
5. Номер хук передаёт в `tracker_issue.py`, это та же проверка, что у `check-branch-name`. Трекер и проект определяет резолвер трекера проекта (поле `tracker` или `origin`), а `gh`/`glab` получают явный `-R`. Проверку `tracker_issue.py` пропускает, если трекер локальный, путь проекта неизвестен, пакета `.harness/health` нет или CLI не установлен. Если Python нет, хук блокирует создание, как и `check-branch-name`.
6. Если issue не найдена, issues в проекте отключены, CLI не авторизован или проект недоступен, хук прерывает вызов инструмента и называет причину.
## 3. Контракты
- **Вход (Input/Brief):** JSON с аргументами вызова `EnterWorktree` через `stdin`. Поле `"name"` необязательно.
- **Выход (Output/Report):** код `0`, если проверка прошла или имени нет. Код `2` и причина в `stderr`, если имя нарушает соглашение или issue не удалось подтвердить: issue не найдена, issues отключены, нет авторизации, проект недоступен, CLI не ответил за 10 с или завершился с нераспознанной ошибкой.
## Источник

[branch_names.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/branch_names.py)

## Смотрите также {#see-also}

- [check-branch-name](check-branch-name.md): та же проверка для `git checkout -b` и `git switch -c`.
- [Worktrees](../concepts/worktrees.md): когда работать в worktree и кто его создаёт.
- [project.json](../getting-started/settings/project.md): поля `branch_pattern` и `tracker`.
- [Политика и профили hooks](../reference/hooks.md): как разрешить имя один раз и что ещё снимает человек.
