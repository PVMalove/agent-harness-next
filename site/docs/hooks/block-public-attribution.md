# block-public-attribution

## 1. Название и локализация

- **Английское название:** block-public-attribution
- **Русский перевод / Суть:**

```text
Блокировка AI-атрибуции в публичных Git-метаданных
```

## 2. Полное описание

Хук `PreToolUse(Bash)` проверяет публичный текст, который агент публикует по [правилам Git workflow](../agents/git-workflow.md): сообщения коммитов, title и body PR/MR, push и тексты трекера (issue, комментарии и notes в GitHub и GitLab).

Имена ассистентов и моделей (Claude, Codex, OpenAI, ChatGPT, GPT, Copilot, Gemini) разрешены как словарь проекта, в том числе в путях `.claude/` и `CLAUDE.md`. Трейлеры `Co-Authored-By` разработчиков тоже разрешены. Когда агент формирует коммит, он не добавляет себя в авторы или соавторы.

Для всех поверхностей действует одно правило. Хук запрещает:

- подписи известных ассистентов в `Co-Authored-By`;
- фразы "generated/written/created/authored/produced by/with/using/via <ассистент>" и такие же фразы с отдельным словом `AI` вместо имени ассистента;
- пометку `AI-generated`;
- ссылки на сессии ассистентов (`claude.ai/`, `chatgpt.com/`, `chat.openai.com/`).

Хук узнаёт известные подписи по имени ассистента, но не устанавливает личность автора. Обычные упоминания названий и трейлеры соавторов-разработчиков хук пропускает.

Как хук проверяет команду:
1. Python разбирает JSON и берёт команду из `tool_input.command`.
2. Хук разбирает команду тем же парсером, что и остальные hooks. Тело heredoc — это stdin, а не слова команды, поэтому хук проверяет его, только если оно становится значением аргумента, например `-m "$(cat <<'EOF' ... EOF)"` или `--body "$(cat <<'EOF' ... EOF)"`.
3. Среди запускаемых программ, в том числе внутри `bash -c`, цикла и скобок, хук находит публикации: `git commit`, `git merge`, `git tag`, `git push`, создание и правку PR/MR и issue, комментарии, `gh pr review`, `gh pr close` и `gh issue close` с комментарием, `gh release create|edit`, notes `glab issue|mr note`, `gh api` и `glab api`. Создание MR через `glab api` на `…/merge_requests` хук считает публикацией PR, как `glab mr create`.
4. У `git commit`, `git merge` и `git tag` хук проверяет `-m`/`--message`, `--trailer` и файл `-F`/`--file`. Для каждой команды публикации своя таблица задаёт, какие короткие и длинные флаги несут текст именно в этом CLI:
   - `gh pr create|new|edit|comment|close`, `gh issue create|new|edit|comment|close`: `-t`/`--title`, `-b`/`--body`, `-c`/`--comment` и файл `-F`/`--body-file`;
   - `gh pr review`: `-b`/`--body` и файл `-F`/`--body-file`; `gh release create|edit`: `-t`/`--title`, `-n`/`--notes` и файл `-F`/`--notes-file`;
   - `glab mr create|new|edit|update`, `glab issue create|new|update`: `-t`/`--title`, `-d`/`--description` и файл `--description-file`;
   - `glab issue note`, `glab mr note`: `-m`/`--message`;
   - `gh api`, `glab api`: поля `-F`/`--field` и `-f`/`--raw-field` с ключом `body`, `description` или `title`; значение `-F key=@<path>` хук читает из файла.

   У gh флаг `-d` означает `--draft`, у glab `-b` означает `--target-branch`, а `-m` вне notes задаёт milestone. Такие флаги хук текстом не считает. Хук читает все формы: `-t X`, `-tX`, `-t=X`, кластер `-dt X`, `--title=X` и повторы флага.
5. Строковые значения и содержимое файлов хук сверяет с общим шаблоном атрибуции. Файл должен быть доступен по literal-пути. Если вместо пути стоит переменная shell, `-` или `@-` (stdin) или путь не существует (относительный путь отсчитывается от каталога, в который команда перешла через `cd`), хук блокирует команду с кодом `public-metadata-file-unreadable` и записью [FMEA](../concepts/fmea.md): запишите текст в файл отдельным вызовом, затем повторите публикацию с literal-путём.
6. Для push и для создания или правки PR/MR хук ещё проверяет сообщения локальных, не отправленных коммитов, достижимых из `HEAD` (`git log --no-merges HEAD --not --remotes`).
7. Если хук нашёл запрещённый текст или не смог прочитать файл или значение, он прерывает команду кодом `2` и пишет причину в stderr.

## 3. Контракты

- **Вход (Input/Brief):** JSON вызова инструмента через `stdin`; хук читает `tool_input.command`. Если нужно, хук читает файлы сообщений по путям из аргументов команды и историю локальных коммитов.
- **Выход (Output/Report):** код `0`, если проверка прошла и команду можно выполнить. Если хук нашёл AI-атрибуцию, он пишет сообщение в `stderr` и завершается кодом `2`. Сообщение называет уровень: Git-метаданные или текст трекера. Если payload не содержит строковой `tool_input.command` или Python 3.9+ не найден, хук тоже возвращает код `2`.

## Источник

[public_attribution.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/public_attribution.py)

## Смотрите также {#see-also}

- [Git workflow](../agents/git-workflow.md): правила коммитов, заголовков и тел PR.
- [PR Composer](../agents/pr-composer.md): кто пишет тело PR и по какому шаблону.
- [Трекер задач](../agents/issue-tracker.md): как публиковать issue и комментарии через файл.
- [Артефакты и черновики](../agents/artifacts.md): где лежит файл с телом PR до отправки.
- [Каталог FMEA](../concepts/fmea.md): каталог причин с восстановлением, на который ссылается отказ.
