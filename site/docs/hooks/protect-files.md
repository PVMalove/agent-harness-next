# protect-files

## 1. Название и локализация
- **Английское название:** protect-files (PreToolUse Hook)
- **Русский перевод / Суть:**

```text
Защита файлов, которые Git не вернёт: команда не меняет файлы вне проекта и не удаляет checkout, .git и чужой worktree.
```
## 2. Полное описание
Критичный хук `PreToolUse` для команд, инструментов правки файлов и вызовов MCP. Git возвращает только то, что попало в коммит этого репозитория. Файлы человека в домашнем каталоге, файлы других проектов и незакоммиченную работу после удаления взять неоткуда, поэтому такое действие хук останавливает заранее. Человек может [разрешить его один раз](../concepts/hooks.md#approval).

| Причина | Что остановлено | Примеры |
| --- | --- | --- |
| `outside-workspace` | Запись, удаление и смена прав вне проекта, в том числе на сервере | `rm -rf ~/Documents`, `echo … >> ~/.bashrc`, `dd of=/dev/sda`, `ssh prod 'rm -rf /srv/app'`, `rsync --delete docs/ prod:/srv/www/` |
| `project-loss` | Удаление самого checkout или связанного [worktree](../concepts/worktrees.md) и любая правка служебных файлов `.git` | `rm -rf .`, `find . -delete`, `rm -rf .git`, `rm -rf .harness/.sandboxes/worktrees/<имя>` |

Без вопросов агент меняет:

- файлы проекта и того checkout, в котором выполняется команда;
- содержимое временных каталогов: `$TMPDIR`, `/tmp`, `/var/tmp`, `/dev/shm`;
- кэши в домашнем каталоге, то есть пути со словом `cache`;
- `.harness/.sandboxes/` основного checkout, кроме чужих worktree, и память самого ИИ;
- в `.git` — брошенный замок `*.lock`, черновик сообщения (`COMMIT_EDITMSG`) и каталог `info/`.

Чтение вне проекта хук не ограничивает: `cat ~/.bashrc` проходит, а за ключами следит [protect-secrets](protect-secrets.md). Worktree удаляет `git worktree remove`: Git откажет, если в нём осталась незакоммиченная работа.

**Как хук узнаёт файлы.** Он разбирает команду тем же парсером, что и остальные hooks, и определяет, что каждая программа делает с каждым файлом. Таблица `PROGRAMS` в `file_effects.py` описывает `rm`, `mv`, `cp`, `ln`, `tee`, `sed -i`, `chmod`, `tar`, `curl -o`, `rsync`, `dd` и команды PowerShell вроде `Remove-Item` и `Set-Content`. Хук учитывает перенаправления `>` и `>>`, переход `cd`, символические ссылки и переменные с известным значением, в том числе `$(pwd)` и `$(git rev-parse --show-toplevel)`. Если переменная в `rm -rf "$DIR/"*` не задана, команда удалила бы корень диска, поэтому она остановлена, а `rm -rf "${DIR:?}/"*` проходит.

Команду, которая сама выбирает файлы (`find … -delete`, `find … -exec`, `find … | xargs rm`, `find … | while read f; do rm "$f"; done`), хук оценивает по её условиям. Он спрашивает, дойдёт ли она до того, что нельзя потерять. Поэтому `find . -name '*.pyc' -delete` проходит, а `find . -mtime +7 -delete` нет: под такое условие подходят и файлы `.git`. Шаблон `rm -f *` без `-r` каталоги не удаляет, и его хук пропускает.

Известные ограничения:

- Путь, который станет известен только при запуске (`rm "$(cat list)"`), и файлы, которые меняет скрипт (`python clean.py`), хук не видит. Запись вне проекта в этом случае запрещает песочница ИИ, если она включена.
- Сервер MCP может работать на другой машине, поэтому его вызов хук останавливает, только если пропадёт проект или домашний каталог целиком.
- Файлы контейнера (`docker exec web rm …`) лежат не на этой машине, и хук их не проверяет.
- У инструментов правки (`Write`, `Edit`, `apply_patch`) хук проверяет только потерю проекта и служебных файлов `.git`. Куда инструмент может писать, решает [block-scratch-outside-docs-tasks](block-scratch-outside-docs-tasks.md).
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента через stdin: команда, путь файла, патч или данные вызова MCP и каталог `cwd`.
- **Выход (Output/Report):** код `0`, если действие не трогает чужих файлов. Иначе код `2`, `reason_code` `outside-workspace` или `project-loss` и сообщение в `stderr` с путём и безопасным вариантом. Как этот ответ получает каждый ИИ, описано в [ядре hooks](hook-response.md).
## Источник

[protect_files.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_files.py), [file_effects.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/file_effects.py), [find_files.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/find_files.py), [checkouts.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/checkouts.py)

## Смотрите также {#see-also}

- [block-scratch-outside-docs-tasks](block-scratch-outside-docs-tasks.md): куда могут писать инструменты правки.
- [protect-secrets](protect-secrets.md): как защищено чтение ключей.
- [Worktrees](../concepts/worktrees.md): чужие worktree и безопасное удаление своего.
- [Полезные команды](../guides/commands.md): как разрешить действие через `harness allow`.
- [План доступа worker](../guides/orchestration/access.md): как ограничена файловая система worker.
