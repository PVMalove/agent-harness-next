# block-direct-master

## 1. Название и локализация
- **Английское название:** block-direct-master.sh (PreToolUse Hook), git_hook.py (Git-hooks)
- **Русский перевод / Суть:**

```text
Блокировка прямых коммитов и пушей в защищённые ветки (master, main, base_branch, integration/*, release/*) по правилу "Zero Direct Commits".
```
## 2. Полное описание
Агент не коммитит и не пушит напрямую в защищённые ветки: `master`, `main`, `base_branch` из `.harness/project.json`, `integration/*` и `release/*`. Это правило "Zero Direct Commits" из `.harness/instructions/git-workflow.md`. Его проверяют два слоя.

**Git-hooks сессии — основной запрет.** Настройки Claude Code (`env` в `.claude/settings.local.json`) передают каждой команде агента `core.hooksPath` — абсолютный путь каталога `.claude/hooks` проекта, который записывает `harness init` или `harness update`. Поэтому Git сам запускает `git_hook.py` из этого каталога, в каком бы репозитории ни работала команда. Git сообщает ему ветку и целевые рефы, и способ записи команды (переменная, `eval`, скрипт в файле) решение не меняет.
- `pre-commit` и `pre-merge-commit` отказывают в коммите в защищённую ветку. Исключение — первый коммит документов прожарки (`CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`, `docs/adr/**`, `**/docs/adr/**`) в `integration/<name>`, которой ещё нет на `origin`.
- `reference-transaction` (Git 2.28+) проверяет каждое перемещение защищённой ветки, в том числе через `cherry-pick`, `revert`, `am`, `merge --no-verify` и `update-ref`. Ветку можно сдвинуть только на коммит, который уже есть в ней самой или на remote, поэтому `git pull` работает. Исключение для документов прожарки то же.
- `pre-push` отказывает, если push обновляет или удаляет защищённую ветку. Создать отсутствующую на remote `integration/<name>` или `release/X.Y` можно.
- Если Git не ответил или `.harness/project.json` не читается, коммит и push запрещены.
- После проверки запускается hook самого репозитория с тем же именем: из его `core.hooksPath` или из `.git/hooks`.
- Ветки проверяются в проекте со всеми его worktree и в другом репозитории с установленным harness, если он не временный. В чужом репозитории запускается только его собственный hook, а команды человека вне сессии эти hooks не затрагивают. Отключить их через `--no-verify`, `git -c core.hooksPath=…` или `GIT_CONFIG_*` запрещает [block-dangerous-git](block-dangerous-git.md).

**Хук `PreToolUse(Bash)` — ранний ответ.** `direct_commits.py` проверяет явные вызовы `git commit` и `git push` до запуска команды и отвечает понятной причиной. В Codex, Gemini и Antigravity, где harness не передаёт командам `core.hooksPath`, это единственная локальная проверка.
1. Каталог вызова — `cd` раньше в той же команде, затем `workdir` вызова `exec_command`, затем `cwd` payload, затем корень проекта. Ветку хук спрашивает у git с теми же опциями `-C`, `--git-dir`, `--work-tree`, что у вызова.
2. Переключение ветки раньше в команде учитывается: `git checkout master && git commit -m x` блокируется из issue-ветки, а `git checkout -b feature/issue-1-x && git commit -m x` разрешён из `master`.
3. Push с явным защищённым целевым рефом блокируется из любой ветки, как и push с `--all`, `--branches`, `--mirror` или `*` в рефспеке. Push, у которого все рефспеки задают незащищённые ветки, разрешён и из защищённой ветки. Исключения для новой `integration/<name>`, `release/X.Y` и документов прожарки те же, что у Git-hooks; для последнего команда должна быть одним простым `git commit` с сообщением.
4. Коммит во временном репозитории разрешён в любой ветке: репозиторий лежит в системном каталоге временных файлов, не имеет remote и не относится к проекту.
5. Команду, которую хук не разобрал, и вызов, checkout которого он не определил (`cd "$WT"`, `env -C`, код интерпретатора), он пропускает: в Claude Code решают Git-hooks.

**Граница.** Git до версии 2.28 не вызывает `reference-transaction`, и тогда защищают только `pre-commit`, `pre-merge-commit` и `pre-push`. Hook проекта `post-index-change` в сессии агента не запускается. Если проект перенесли в другой каталог, путь к hooks обновляет `harness update`, а `harness health` сообщает, что hooks не подключены. Локальные hooks останавливают ошибку агента. Окончательный запрет прямого push даёт защита веток на сервере GitHub или GitLab: её включает владелец репозитория.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента Bash через stdin. Хук читает поля `tool_input.command`, `tool_input.workdir` (необязательный параметр `exec_command` второго runtime) и `cwd`. Переменная окружения `CLAUDE_PROJECT_DIR` (по умолчанию `.`) задаёт корень проекта: каталог запуска по умолчанию и место `.harness/project.json`.
- **Выход (Output/Report):** код `0`, если нарушений нет, и команда выполняется. Код `2` и причина в `stderr`, если агент коммитит или пушит в защищённую ветку либо если команда или `workdir` в payload не строка. Код `2` прерывает вызов инструмента. Первый случай получает `reason_code` `direct-commit`, второй — `direct-commit-unresolved` с записью FMEA `hook-direct-commit-unresolved`: выполнить `git commit` или `git push` отдельной простой командой из каталога issue-checkout и повторить. Git-hooks отвечают кодом `1` и строкой `Zero Direct Commits: …` в stderr: Git прерывает коммит или push.
## Источник

[block-direct-master.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/block-direct-master.sh), [direct_commits.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/direct_commits.py), [git_hook.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_hook.py), [pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py)
