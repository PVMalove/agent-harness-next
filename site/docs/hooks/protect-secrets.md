# protect-secrets

## 1. Название и локализация
- **Английское название:** protect-secrets (PreToolUse Hook, Git-hook `pre-commit`)
- **Русский перевод / Суть:**

```text
Защита секретов: значение ключа не попадает в переписку с моделью и в коммит, не уходит в сеть или публичный текст и не пропадает из файла.
```
## 2. Полное описание
Критичный хук `PreToolUse` для команд, чтения и поиска по файлам, правок, открытия страниц и вызовов MCP. Всё, что агент прочитал, остаётся в переписке и журналах, поэтому показанный ему ключ приходится менять. А файл с ключами, который Git не хранит, после удаления не восстановить.

| Причина | Что остановлено | Может ли человек разрешить |
| --- | --- | --- |
| `secret-access` | Секрет увидит модель, он окажется в файле с другим именем или пропадёт | Да, [один раз](../concepts/hooks.md#approval) |
| `secret-leak` | Секрет уйдёт в сеть, в публикуемый текст, в адрес страницы или в данные вызова MCP | Нет: такое действие человек выполняет сам |
| `secret-in-commit` | Коммит добавит секрет в историю Git | Да, один раз |

**Хук следит за значением, а не за именем файла.** Он находит секреты в файле и прослеживает, какие строки останутся после `grep`, `cut`, `sed`, `awk` и `jq` и куда уйдёт вывод. Поэтому обычная работа с настройками не останавливается:

| Разрешено | Остановлено |
| --- | --- |
| `grep PORT .env`, `cut -d= -f1 .env`, `grep -c KEY .env` | `cat .env`, `grep -i key .env`, чтение `.env` инструментом |
| `source .env && make run`, `docker run --env-file .env web` | `echo $API_TOKEN`, `gh auth token` |
| `cp .env .env.local` | `cp .env notes.txt` |
| `echo DEBUG=1 >> .env`, замена `PORT=3000` в `.env` | `rm .env`, `echo PORT=1 > .env`, правка, которая убирает ключ |
| `curl -H "Authorization: Bearer $TOKEN" …`, `ssh -i id_ed25519 prod` | `curl -d @.env …`, `scp .env prod:/tmp/`, `gh gist create .env` |

Поиск по каталогу (`grep -r`, `rg`) хук останавливает, только если выражение находит строку с секретом: `grep -rn PORT .` проходит и тогда, когда в каталоге лежит `.env`.

**Что считается секретом:**

- значения ключей и паролей в файлах, где их обычно держат: `.env*`, `*.pem`, `*.key`, `*.tfvars`, `credentials.json`, `secrets.yaml`, `.npmrc`, `.pypirc` и похожие;
- файлы, секретные целиком: закрытые ключи SSH, `*.p12`, `*.jks`, `.netrc`, `.pgpass`;
- каталоги, где программы и сами ИИ хранят вход человека: `~/.ssh`, `~/.aws`, `~/.kube`, `~/.config/gh`, `~/.codex/auth.json`;
- переменные окружения с ключами, потому что их наследует каждая команда агента;
- ключ известного вида, например токен GitHub, в самой команде, тексте PR, адресе страницы или данных вызова MCP.

Файл, который лежит в Git, и файл без значений ключей (`.env.example`) секретом не считаются.

**В коммите** hook проверяет только строки, которые коммит добавляет. В обычном файле он ищет ключ известного вида и пароль в адресе чужой машины, а в `.env` и похожих файлах — любое значение, которое названо секретом. Файл ключа (`id_rsa`, `*.p12`) он не пропускает целиком. Ту же проверку выполняет Git-hook `pre-commit`, поэтому её проходят и коммит из скрипта, и коммит человека: человека Git спрашивает в терминале. Строки, которые принесло слияние, уже есть в истории и не проверяются.

Известные ограничения:

- Хук не видит файл, который читает скрипт (`python show.py`), и переменную, которую печатает он сам.
- Поиск в интернете Codex hooks не показывает.
- Сложное выражение `sed` или `awk` хук не вычисляет: он считает, что такая команда печатает файл целиком.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента через stdin: команда, путь, новый текст файла, адрес страницы или данные вызова MCP и каталог `cwd`.
- **Выход (Output/Report):** код `0`, если секрет остаётся на месте. Иначе код `2`, `reason_code` `secret-access`, `secret-leak` или `secret-in-commit` и сообщение в `stderr`: где лежит секрет и как обойтись без него. Самого значения в сообщении нет.
## Источник

[protect_secrets.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_secrets.py), [commit_secrets.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/commit_secrets.py), [secret_patterns.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/secret_patterns.py), [text_filters.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/text_filters.py), [file_effects.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/file_effects.py)

## Смотрите также {#see-also}

- [Секреты и токены](../getting-started/settings/secrets.md): где harness ждёт токены и как не положить их в Git.
- [check-prompt-secrets](check-prompt-secrets.md): что делать, если ключ уже вставлен в запрос.
- [install-and-update](install-and-update.md): как ставится `pre-commit`, который ищет секреты в коммите.
- [Полезные команды](../guides/commands.md): как показать агенту нужное значение один раз.
- [Политика и профили hooks](../reference/hooks.md): что записывается в журнал решений.
