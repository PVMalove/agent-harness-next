# block-dangerous-git

## 1. Название и локализация
- **Английское название:** block-dangerous-git
- **Русский перевод / Суть:**

```text
Блокировка опасных Git-команд
```
## 2. Полное описание
Хук `PreToolUse(Bash)` не даёт агенту запустить Git-команды, которые теряют работу: `git reset --hard`, `git clean -f`, `git branch -D`, `git checkout .`, `git restore .`, `git push --force`, `git stash drop` и `git stash clear`. Полный список — в таблице ниже. Он запрещает и `--no-verify` у команд, которые создают или отправляют коммиты. Такую операцию человек может [разрешить один раз](../concepts/hooks.md#approval). Скрипт взят из скилла "git-guardrails-claude-code", но обычный `git push` он намеренно не блокирует: пуш в защищённые ветки запрещает отдельный хук [block-direct-master](block-direct-master.md).

| Операция | Почему запрещена |
| --- | --- |
| `reset --hard`, `reset --merge`, `clean -f`, `checkout -f`, `switch -f`, `switch --discard-changes` | Стирают незакоммиченную работу |
| `checkout`, `restore` и `rm -f` для всего каталога (`.`, `./`, `:/`, `*`, `..`) | Стирают незакоммиченную работу сразу во всех файлах |
| `worktree remove --force` | Удаляет worktree вместе с незакоммиченной работой |
| `branch -D`, `update-ref -d` | Удаляют ветку или другой ref без проверки, что коммиты слиты |
| `stash drop`, `stash clear` | Удаляют записи из стека, общего для всех worktree |
| `reflog delete`, `reflog expire`, `gc --prune=now`, `prune` | Удаляют последнюю возможность вернуть коммит |
| `push --force`, `push --mirror` | Перезаписывают чужие коммиты и ветки на сервере |
| `--no-verify` у `commit`, `push`, `merge`, `pull`, `rebase`, `am`, `cherry-pick`, `revert` | Пропускает Git-hooks проекта |
| `gh repo delete`, `glab repo delete` | Удаляют репозиторий |

Операции, которые Git может отменить или которые нужны в обычной работе, разрешены: `merge --abort`, `checkout -- <файл>`, `restore <файл>`, `clean -n`, `reflog expire --dry-run`, `push --delete` своей ветки. Настройки `-c clean.requireForce=false` и `-c gc.pruneExpire=now` хук приравнивает к опциям `--force` и `--prune=now`. Перечень составлен по каталогу правил [cc-safety-net](https://github.com/kenryu42/cc-safety-net) (MIT) и хранится в `git_rules.py`.

У `git push` хук запрещает только безусловную перезапись в любой записи: `--force`, `-f` (в том числе `-uf`) и refspec с плюсом (`+HEAD:<ветка>`). `git push --force-with-lease` разрешён, потому что Git откажет, если в удалённой ветке появились коммиты, которых агент не видел. Его же использует `coordinator.py` при обновлении PR.

Стек stash общий для основного checkout и всех [worktree](../concepts/worktrees.md), поэтому `drop` и `clear` могут удалить чужую работу. `git stash push`, `list`, `apply` и `pop` разрешены: `pop` удаляет запись только после того, как её изменения успешно применены.

С `--no-verify` Git не запускает Git-hooks проекта, поэтому ошибка, которую они находят, попала бы в коммит или в удалённую ветку. Хук запрещает эту опцию у всех команд из таблицы, а у `git commit` ещё и короткую `-n` и кластер `-anm`. У `git push` опция `-n` означает пробный запуск, поэтому она разрешена. Текст `--no-verify` в сообщении коммита (`-m`, `-F`) хук опцией не считает. По той же причине он запрещает эти команды с `git -c core.hooksPath=…`, с присваиванием `GIT_CONFIG_COUNT`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_KEY_<n>` или `GIT_CONFIG_VALUE_<n>` и после `env -i`: так отключились бы и Git-hooks сессии.

Хук разбирает команду как shell тем же парсером, что и остальные hooks, а не ищет строку в сыром тексте. Буквальное значение переменной он подставляет: `G=reset; git $G --hard` блокируется. Он блокирует только запуск `git`: слово команды, в том числе внутри `$(...)`, обратных кавычек, `sh -c`/`bash -c`, `eval` и тела heredoc, которое подаётся в оболочку (`bash <<'EOF'`). Текст, который `echo` или `printf` передаёт в оболочку через `|`, `<<<` или `<(...)` (`echo "..." | sh`), хук тоже разбирает как скрипт. Аргументы файла-скрипта (`bash run.sh -m '...'`) — данные. Та же строка в кавычках, в аргументе другого интерпретатора (`python -c "..."`) или в теле heredoc для не-оболочки (`python - <<'EOF'`) считается данными, и команда проходит. Команду, которую разобрать не удалось (например, кавычка не закрыта), хук пропускает.

Хук находит подкоманду `git` после любых глобальных опций (`-C <path>`, `-c <name>=<value>`, `--git-dir`, `--work-tree`, `--no-pager`, `-p` и остальных из `git --help`) и читает опции подкоманды в любом порядке и форме, в том числе сокращённые (`--forc`): `git -C dir reset --hard`, `git clean -df`, `git clean --force`, `git branch --delete --force`, `git checkout -- .` блокируются. `git restore --staged .` только снимает индекс и проходит. Безопасные формы проходят, как раньше: `git -C <path> branch -d`, `git -C <path> status`, `git clean -n`.

Сообщение для `git branch -D` называет замену: `harness branch-delete <repo> <branch>` сама удаляет локальную ветку слитого тикета, если ветка соответствует `branch_pattern`, не извлечена ни в одном worktree, а её вершина достижима из `refs/remotes/origin/*` или совпадает с head-коммитом слитого PR/MR. При отказе команда называет невыполненное условие. Сам хук остаётся строгим и исключений не знает.

Известные ограничения:

- Хук не видит команду, которую запускает другой интерпретатор (`python -c "os.system(...)"`), и содержимое файла, переданного в оболочку (`cat x | sh`, `bash script.sh`). Перезапись общей ветки окончательно запрещают правила веток на сервере.
- Значение переменной, которое команда вычисляет при запуске, хуку неизвестно, поэтому `git $(cat x)` проходит.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента через stdin; команда лежит в поле `tool_input.command`.
- **Выход (Output/Report):** код `0`, если опасных шаблонов нет. Если команда заблокирована, код `2` и сообщение в `stderr` с найденным шаблоном. Через [ядро hooks](hook-response.md) вердикт получает `reason_code` `dangerous-git`, а для `git branch -D` — `branch-force-delete` с записью FMEA `hook-branch-force-delete`: удалить слитую ветку командой `harness branch-delete <repo> <branch>` и повторить. Если Python 3.9+ не найден или рядом нет целых `git_rules.py`, `git_calls.py` и `shell_parser.py`, хук блокирует любую команду кодом `2`.
## Источник

[git_rules.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/git_rules.py)

## Смотрите также {#see-also}

- [block-direct-master](block-direct-master.md): как защищены ветки `master`, `integration/*` и `release/*`.
- [call-guard](call-guard.md): что происходит с теми же командами внутри скрипта.
- [Worktrees](../concepts/worktrees.md): почему стек stash общий и как удалять worktree без потери работы.
- [Полезные команды](../guides/commands.md): как разрешить остановленную команду через `harness allow`.
- [Политика и профили hooks](../reference/hooks.md): остальные коды причин и сроки разрешений.
