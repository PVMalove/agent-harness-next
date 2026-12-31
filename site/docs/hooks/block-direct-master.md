# block-direct-master

## 1. Название и локализация
- **Английское название:** block-direct-master (PreToolUse Hook), git_hook.py (Git-hooks)
- **Русский перевод / Суть:**

```text
Блокировка прямых коммитов и пушей в защищённые ветки (master, main, base_branch, integration/*, release/*) по правилу "Zero Direct Commits".
```
## 2. Полное описание
Агент не коммитит и не пушит напрямую в защищённые ветки: `master`, `main`, [`base_branch`](../getting-started/settings/project.md) из `.harness/project.json`, `integration/*` и `release/*`. Это правило "Zero Direct Commits" из `.harness/instructions/git-workflow.md`. Его проверяют два слоя.

**Git-hooks — основной запрет.** Git сам запускает `git_hook.py` из каталога `.claude/hooks` проекта и сообщает ему ветку и целевые рефы, поэтому способ записи команды (переменная, `eval`, скрипт в файле) решение не меняет. К hooks ведут два пути:
- сессия Claude Code и её worker-ы получают `core.hooksPath`, абсолютный путь `.claude/hooks`, из `env` файла `.claude/settings.local.json`. Hooks работают в каждом репозитории, с которым работает команда;
- остальные ИИ, скрипты и человек вызывают их через файлы в `.git/hooks`, которые ставят `harness init` и [`harness update`](../guides/update.md) ([Git-hooks репозитория](install-and-update.md#git-hooks)).

Что проверяет каждый hook:
- `pre-commit` и `pre-merge-commit` останавливают коммит в защищённую ветку. Исключение — первый коммит [документов прожарки](../skills/publish-epic.md) (`CONTEXT.md`, `CONTEXT-MAP.md`, `**/CONTEXT.md`, `docs/adr/**`, `**/docs/adr/**`) в `integration/<name>`, которой ещё нет на `origin`. `pre-commit` ещё ищет в коммите секреты ([protect-secrets](protect-secrets.md)).
- `reference-transaction` (Git 2.28+) проверяет каждое перемещение защищённой ветки, в том числе через `cherry-pick`, `revert`, `am`, `merge --no-verify` и `update-ref`. Ветку можно сдвинуть только на коммит, который уже есть в ней самой или на remote, поэтому `git pull` и `git fetch origin master:master` работают. Если локальный репозиторий об этом коммите на remote ещё не знает, hook перед отказом спрашивает сам remote и ждёт ответа до 20 секунд. Исключение для документов прожарки то же.
- `pre-push` останавливает push, который обновляет или удаляет защищённую ветку. Создать отсутствующую на remote `integration/<name>` или `release/X.Y` можно. ИИ не может и стереть чужую работу: push, который убирает из ветки коммит, неизвестный этому репозиторию, отклоняется с советом выполнить `git fetch`.
- `commit-msg` не пропускает подпись ассистента в сообщении коммита ИИ ([block-public-attribution](block-public-attribution.md)).
- Если Git не ответил, не показал содержимое коммита или `.harness/project.json` не читается, ИИ получает отказ.
- Python hooks ищут в `PATH`. В Windows заглушку `python3` из Microsoft Store, которая ничего не запускает, они пропускают.
- После проверки запускается hook самого репозитория с тем же именем: из его `core.hooksPath` или из `.git/hooks`. Остальные Git-hooks в `.claude/hooks`, например `applypatch-msg`, `post-checkout` и `prepare-commit-msg`, ничего не проверяют: они только передают вызов hook-у репозитория, чтобы он работал и при `core.hooksPath` harness.
- Ветки проверяются в проекте со всеми его worktree и в другом репозитории с установленным harness, если он не временный. В чужом репозитории запускается только его собственный hook. Отключить их через `--no-verify`, `git -c core.hooksPath=…` или `GIT_CONFIG_*` ИИ не даёт [block-dangerous-git](block-dangerous-git.md), а внутри скрипта — [обёртка `git`](call-guard.md).

**Человека Git спрашивает в терминале.** Вместо отказа появляется вопрос: `Zero Direct Commits: коммит в защищённую ветку 'master'. Продолжить? [y/N]`. Ответ «да» действует десять минут для коммитов в эту ветку, о push спрашивают отдельно. Первый коммит нового репозитория и первая отправка ветки, которой ещё нет на remote, проходят без вопроса. Без терминала (кнопка редактора, скрипт) спросить нельзя, поэтому Git останавливает команду и предлагает повторить её в терминале. В Windows это PowerShell или cmd: окно Git Bash (mintty) может не показать вопрос. Скрипт, который коммитит в защищённую ветку намеренно, отключает hooks для своего вызова: `git -c core.hooksPath=/dev/null commit …`.

**Хук `PreToolUse(Bash)` — ранний ответ.** `direct_commits.py` проверяет явные вызовы `git commit` и `git push` до запуска команды и отвечает понятной причиной.
1. Каталог вызова — `cd` раньше в той же команде, затем `workdir` вызова `exec_command`, затем `cwd` payload, затем корень проекта. Ветку хук спрашивает у git с теми же опциями `-C`, `--git-dir`, `--work-tree`, что у вызова.
2. Переключение ветки раньше в команде учитывается: `git checkout master && git commit -m x` блокируется из issue-ветки, а `git checkout -b feature/issue-1-x && git commit -m x` разрешён из `master`.
3. Push с явным защищённым целевым рефом блокируется из любой ветки, как и push с `--all`, `--branches`, `--mirror` или `*` в рефспеке. Push, у которого все рефспеки задают незащищённые ветки, разрешён и из защищённой ветки. Исключения для новой `integration/<name>`, `release/X.Y` и документов прожарки те же, что у Git-hooks; для последнего команда должна быть одним простым `git commit` с сообщением.
4. Коммит во временном репозитории разрешён в любой ветке: репозиторий лежит в системном каталоге временных файлов, не имеет remote и не относится к проекту.
5. Команду с незакрытой кавычкой, которую не выполнит и сам Bash, и вызов, checkout которого он не определил (`cd "$WT"`, `env -C`, код интерпретатора), он пропускает: решают Git-hooks.

**Граница.** Git до версии 2.28 не вызывает `reference-transaction`, и тогда защищают только `pre-commit`, `pre-merge-commit` и `pre-push`. Hook проекта `post-index-change` в сессии агента не запускается. Если проект перенесли в другой каталог, путь к hooks обновляет `harness update`, а `harness health` сообщает, что hooks не подключены. Локальные hooks останавливают ошибку агента. Окончательный запрет прямого push даёт защита веток на сервере GitHub или GitLab: её включает владелец репозитория.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента Bash через stdin. Хук читает поля `tool_input.command`, `tool_input.workdir` (необязательный параметр `exec_command` Codex) и `cwd`. Переменная окружения `CLAUDE_PROJECT_DIR` (по умолчанию `.`) задаёт корень проекта: каталог запуска по умолчанию и место `.harness/project.json`.
- **Выход (Output/Report):** код `0`, если нарушений нет, и команда выполняется. Код `2` и причина в `stderr`, если агент коммитит или пушит в защищённую ветку либо если команда или `workdir` в payload не строка. Код `2` прерывает вызов инструмента. Первый случай получает `reason_code` `direct-commit`, второй — `direct-commit-unresolved` с записью FMEA `hook-direct-commit-unresolved`: выполнить `git commit` или `git push` отдельной простой командой из каталога issue-checkout и повторить. Git-hooks отвечают кодом `1` и строкой `Zero Direct Commits: …` в stderr: Git прерывает коммит или push. С переменной `HARNESS_ONLY_CHECK=1` файл из `.claude/hooks` только проверяет и hook репозитория не запускает.
## Источник

[direct_commits.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/direct_commits.py), [git_hook.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_hook.py), [git_calls.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_calls.py), [shell_parser.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/shell_parser.py)

## Смотрите также {#see-also}

- [Git workflow](../agents/git-workflow.md): ветки, база задачи и порядок работы с PR.
- [project.json](../getting-started/settings/project.md): поля `base_branch` и `branch_pattern`.
- [/publish-epic](../skills/publish-epic.md): кто создаёт `integration/*` и коммитит в неё документы прожарки.
- [install-and-update](install-and-update.md): как ставятся Git-hooks и что делать со своим `core.hooksPath`.
- [Выпуск версии](../guides/release.md): откуда берутся ветки `release/X.Y`.
