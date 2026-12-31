# block-pr-merge

## 1. Название и локализация
- **Английское название:** block-pr-merge (PreToolUse Hook)
- **Русский перевод / Суть:**

```text
Запрет автослияния PR/MR: агент не может выполнить `gh pr merge` и `glab mr merge` (включая алиас `glab mr accept`), поэтому слияние остаётся за человеком.
```
## 2. Полное описание
Хук `PreToolUse(Bash)` не даёт агенту слить Pull Request или Merge Request. Так хук проверяет правило "Zero Auto-Merge" из [`.harness/instructions/git-workflow.md`](../agents/git-workflow.md), одинаково для GitHub (`gh`) и GitLab (`glab`).

Решение принимает `pr_commands.py`: общий разбор `shell_parser.py` называет ему программы, которые запускает команда.

- **Блокируется запуск** `gh pr merge`, `glab mr merge` и `glab mr accept`, в том числе в цепочке, после `sudo`, `env` или `timeout`, внутри `bash -c`, `eval`, `$(…)`, в тексте, который исполняет оболочка (heredoc, `echo … | sh`), и через переменную с буквальным значением (`G=gh; $G …`).
- **Блокируется слияние через API.** Вызов `gh api`, `glab api`, `curl` или `wget`, который сливает PR/MR или ветку: `PUT …/pulls/<n>/merge`, `PUT …/merge_requests/<n>/merge`, `POST repos/<owner>/<repo>/merges` и GraphQL-мутации `mergePullRequest`, `enablePullRequestAutoMerge`, `enqueuePullRequest`, `mergeBranch`, `mergeRequestAccept`. Чтение того же адреса разрешено: `gh api repos/o/r/pulls/5/merge` только отвечает, слит ли PR.
- **Текст не блокируется.** Те же слова в аргументе `grep` или `echo`, в сообщении коммита, в тексте комментария и в heredoc, который записывается в файл или передаётся Python, — это данные.
- Payload без строковой команды хук проверяет по сырому тексту. Без Python и при частичной копии `pr_commands.py` он блокирует любую команду.

**Граница.** Хук останавливает явную команду агента. Слияние через вычисляемую переменную или alias он пропускает, а в скрипте его останавливает [обёртка `gh` и `glab`](call-guard.md). Окончательный запрет даёт сервер: правила веток GitHub или GitLab, которые требуют одобрения человека. Их включает владелец репозитория.
## 3. Контракты
- **Вход (Input/Brief):** JSON-payload вызова инструмента Bash через стандартный ввод (`stdin`); решение принимается по полю `tool_input.command`.
- **Выход (Output/Report):**
  - **Успех (Разрешение):** код `0` и пустой вывод, если команда не запускает слияние.
  - **Отказ (Блокировка):** код `2` и сообщение в `stderr` с причиной запрета, если команда запускает слияние, если Python не найден или `pr_commands.py` не дал решения.
## Источник

[pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py)

## Смотрите также {#see-also}

- [Git workflow](../agents/git-workflow.md): кто и когда сливает PR.
- [/to-pull-requests](../skills/to-pull-requests.md): что агент делает вместо слияния: открывает PR и ведёт его до решения человека.
- [Публикация и PR](../guides/orchestration/publish.md): как публикацию и PR ведёт coordinator.
- [call-guard](call-guard.md): запрет слияния внутри скрипта.
- [Hooks и профили](../concepts/hooks.md): почему этот отказ нельзя снять.
