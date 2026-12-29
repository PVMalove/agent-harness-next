# protect-hook-policy

## 1. Название и локализация
- **Английское название:** protect-hook-policy (PreToolUse Hook)
- **Русский перевод / Суть:**

```text
Защита политики hooks и мутационного QA: запрет агенту менять ключи hook_policy и quality_metrics.mutation, файл .harness/mutation-waivers.json, настройки и каталоги hooks; запись в .harness/project.json через shell идёт только по ручному подтверждению человека.
```
## 2. Полное описание
Критичный hook `PreToolUse` для Bash и инструментов файлов (`Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `apply_patch` второго runtime). Он защищает политику hooks во всех профилях (`minimal`, `standard`, `strict`): блокирует правку, а запись в `.harness/project.json` через shell отдаёт на ручное подтверждение человека (см. раздел про Bash). Решение не зависит от роли и окружения: `HOOK_PROFILE` и подобные переменные hook не читает. Политику hooks меняет человек (ADR 0024, раздел 1), как и политику мутационного QA со списком подтверждённых эквивалентных мутантов (ADR 0054).

Решение принимает `protect_hook_policy.py` по принципу fail closed. Действие проходит, только если модуль вернул код `0` и слово `allow`. Если Python нет, модуль вернул другой код или скопирован не полностью, hook возвращает код `2`. Через конверт `hook_response.py` hook отвечает вердиктом с `hook_id` `protect-hook-policy` и одним из `reason_code`, который сценарий называет префиксом `[reason_code]` в первой строке stderr.

**Инструменты файлов.** Путь из `file_path`/`notebook_path` hook разрешает через `realpath` относительно `cwd` payload и сравнивает по хвосту. Поэтому symlink на защищаемый файл, каталог-symlink, другой checkout или worktree решение не меняют. Регистр имён hook не различает.
- `.claude/settings*.json`, `.codex/hooks.json` и всё внутри каталогов `.claude/hooks` и `.codex/hooks`: блок с кодом `agent-config-edit`.
- `.harness/project.json`: правка разрешена, только если разобранный ключ `hook_policy` до и после неё совпадает. Hook сравнивает разобранные значения, а не байты; отсутствие ключа тоже считается значением. Если ключ добавлен, изменён или удалён, hook блокирует с кодом `hook-policy-changed`. Код `hook-policy-unparseable` hook даёт, если JSON до или после правки не разбирается, не является объектом или содержит повторяющийся ключ, либо результат правки нельзя вычислить заранее (`old_string` не найден или неоднозначен, `NotebookEdit`). Ключ `quality_metrics.mutation` hook сравнивает так же, но его изменение блокирует с кодом `hook-policy-protected`. Правка других ключей разрешена.
- `.harness/mutation-waivers.json`: создание, правка и удаление блокируются с кодом `hook-policy-protected`. Одноимённый файл вне каталога `.harness` инструменты файлов правят свободно.

**Bash, настройки и каталоги hooks.** Shell-запись в те же пути hook блокирует с кодом `agent-config-edit`; человек её подтвердить не может. Каталог `.claude` или `.codex` целиком тоже защищён, потому что вместе с ним меняются настройки и hooks. Записью считается:
- перенаправление в файл: `echo … > .claude/settings.json`;
- программа, которая меняет названные файлы: `rm`, `mv`, `chmod`, `tee`, `truncate`, `ln`, `dd of=`, `touch`, `sed -i`, распаковка `tar` и `unzip`, а у `cp`, `install` и `rsync` — только путь назначения;
- `git checkout|restore|rm|mv|clean|stash` с таким путём, `find` с `-delete` или с запуском такой программы;
- код `python -c`/`perl -e`, который называет эти пути и пишет, переименовывает или удаляет файлы.

Чтение, запуск hook (`bash .claude/hooks/x.sh`), копирование из этих каталогов и запись в другие файлы `.claude` (`.claude/skills/…`) разрешены.

Значение переменной hook не знает, поэтому путь вида `"$CLAUDE_PROJECT_DIR/.claude/hooks"` он защищает по хвосту. Копия в системном временном каталоге вне проекта настройками проекта не считается: команды с `/tmp/demo/.claude`, `$TMPDIR/.claude` и `$D/.claude` после `D=$(mktemp -d)` разрешены.

**Bash, `.harness/project.json` и `.harness/mutation-waivers.json`.** Запись в `.harness/mutation-waivers.json` hook блокирует без запроса (`hook-policy-protected`), даже если та же команда пишет и в `.harness/project.json`. Любая запись в `.harness/project.json` требует ручного подтверждения человека (`project-json-shell-write`). В Claude Code (задан `CLAUDE_PROJECT_DIR`) hook отвечает вердиктом `ask`: runtime показывает запрос с причиной, а человек подтверждает или отклоняет. Агент пишет в `description` команды, что и зачем меняется. Вне Claude Code и без конверта `hook_response.py` тот же отказ остаётся блоком (код `2`). Записью в любой из двух файлов hook считает:
- перенаправление в этот файл (`>`, `>>`, `>|`, `&>`, `<>`, с номером дескриптора и heredoc). Цели перенаправлений находит строгий лексер `pr_commands.StrictLexer` (`strict_redirections`);
- упоминание файла аргументом любой программы, кроме читающих. Читающие: `cat`, `grep`, `rg`, `head`, `tail`, `wc`, `ls`, `jq`, `diff`, `sed` без `-i`/`--in-place`, `find` без действий (`-delete`, `-exec`, `-execdir`, `-ok`, `-okdir`, `-fprint`, `-fprint0`, `-fprintf`, `-fls`), `python -m json.tool <файл>`, `gh` и `glab` без `download` и `clone`, `echo`, `printf`, `cd` и безопасные подкоманды git (`status`, `diff`, `log`, `show`, `add`, `commit`, `blame`, `ls-files` и т. п.). У `cp`, `install` и `rsync` источник тоже только читается (`cp .harness/project.json /tmp/copy.json`), если опции стоят перед путями и среди них нет `-t`, `-l` и подобных. Пишущие, например: `tee`, `cp` в этот файл, `mv`, `dd of=`, `truncate`, `ln`, `sed -i`, `git checkout|restore`, код интерпретатора (`python -c`, `perl -pi`), `bash -c`;
- файл, в который пишет читающая программа: команда `w` у `sed` (`sed 'w <файл>'`) и опция `--output` у git (`git show --output=<файл>`);
- имя файла в команде с heredoc или `<<<`, код которых исполняет интерпретатор (`python3 - <<'EOF'`, `bash <<'EOF'`, `cat <<'EOF' | sh`). Код hook не разбирает, поэтому подтверждение нужно и для кода, который файл только читает. Heredoc как данные (`cat > notes.txt <<'EOF'`, `git commit -F - <<'EOF'`) разрешён;
- программу за обёрткой `command`, `env`, `sudo` или `timeout` hook оценивает так же, как без обёртки: `command ls .harness` и `timeout 5 sed -n 1,5p .harness/project.json` разрешены, а `sudo cp a .harness/project.json` блокируется. Опции обёртки hook разбирает по таблице `WRAPPERS`. Обёртку с опцией не из таблицы (`env -C`, `env -S`, `sudo -D`, `sudo -e`) hook сам считает пишущей программой. Присваивание `env F=.harness/project.json` перед пишущей программой тоже считается упоминанием;
- слово, которое указывает на каталог `.harness`, у любой пишущей программы (не из читающих; для git не из безопасных подкоманд). Команды `git checkout <ref> -- .harness`, `git restore --source=<ref> .harness`, `cp -r <каталог>/. .harness/`, `tar -C .harness -xf <архив>`, `unzip … -d .harness`, `rsync`, `mv .harness …`, `rm -rf .harness` заменяют или удаляют `.harness/project.json` вместе с защищёнными ключами, поэтому для них действует ручное подтверждение, даже если в каталоге лежит `mutation-waivers.json`. Чтение каталога (`ls`, `git -C .harness status`) и запись в другие файлы под ним (`cp a .harness/notes.txt`) разрешены;
- слово, которое называет файл по имени `project.json` или `mutation-waivers.json`, по пути после `realpath` относительно `cwd`, корня проекта и целей `cd` команды (в том числе через symlink) или по glob (`.harness/proj*.json`).

**apply_patch второго runtime.** Второй runtime присылает правку файлов как `tool_name: "apply_patch"` с телом патча в `tool_input.command`. Адаптер `apply_patch_payload.py` разбирает патч так же, как runtime (heredoc-обёртка `<<EOF`, пробелы вокруг маркеров, `*** Environment ID:`, `*** End of File`, `*** Move to:`). Пути заголовков `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:` он превращает в абсолютные от `cwd` payload. Каждый путь получает то же решение, что `Write`/`Edit`, и патч на несколько файлов блокируется, если заблокирован хотя бы один путь. Для `.harness/project.json` защищённые ключи до и после правки адаптер вычисляет по семантике runtime:

- Add: содержимое патча;
- Delete и Move с файла: файла больше нет;
- Update: применённые чанки (поиск строк с допуском по пробелам и типографским символам, как у runtime). Если строки Update в файле не найдены, hook даёт `hook-policy-unparseable`.

Патч, который runtime сам бы отверг (нет `*** Begin Patch`/`*** End Patch`, пустой путь, пустой Update, мусор после `*** End Patch`), и `tool_input.command` не строкой hook блокирует с кодом `apply-patch-unparseable` и подсказкой о формате патча. Delete или Move `.harness/project.json` без защищённых ключей разрешены: ключи не меняются.

**apply_patch в Bash.** Эта проверка дополняет правила Bash выше и никогда не снимает их отказ. Если в команде есть слово `apply_patch` и строка `*** Begin Patch`, shell-форму `[cd <каталог> &&] apply_patch <<'EOF'` разбирает адаптер, и каждую операцию hook проверяет как патч выше. Неразбираемое тело такой формы даёт `apply-patch-unparseable`. Команду другой формы hook разбирает по заголовкам патча в тексте: путь к настройкам или каталогам hooks (от `cwd`, корня проекта и целей `cd`) даёт `agent-config-edit`, путь к `.harness/mutation-waivers.json` даёт `hook-policy-protected`, путь к `.harness/project.json` даёт `hook-policy-unparseable`.

Команду вне строгого подмножества bash (`$`, обратные кавычки, скобки) hook разбирает общим разбором `pr_commands.parse`. Цель перенаправления в ней hook ищет по тексту и блокирует присваивание значения с `project.json` или `mutation-waivers.json` переменной и код интерпретатора с таким именем. Чтение файла и запись в другие файлы разрешены.

Для этих двух файлов hook решает по упоминанию, а не по доказанной записи (fail closed). Программа, которой нет среди читающих, получает отказ, если в её аргументах есть текст `project.json` или `mutation-waivers.json`, даже когда файл она не пишет (`node format.mjs .harness/project.json`). Для `mutation-waivers.json` человек такой отказ не снимает, поэтому сообщение hook подсказывает выход. Текст для трекера передавайте через `--body-file`, а файл читайте инструментом `Read`. Поведение закреплено тестом `test_a_possible_target_still_needs_confirmation`.

Остаточные ограничения: запись через скрипт в файле, косвенность через переменные, программы, в аргументах которых файл не назван (`find . -name 'mutat*' -delete`, `echo <файл> | xargs rm`, `echo 'rm <файл>' | bash`), раскрытие скобок (`{a,b}`) и glob вместе с подстановкой `$`. Запись в настройки и каталоги hooks из heredoc интерпретатора (`python3 - <<EOF`) hook тоже не распознаёт. Waivers он защищает только по пути `.harness/mutation-waivers.json`: файл по другому пути из `quality_metrics.mutation.waivers_path` он не защищает.

## 3. Контракты
- **Вход (Input/Brief):** JSON-payload PreToolUse через stdin: `tool_name`, `tool_input` (`command` либо `file_path`/`notebook_path` с содержимым правки; у `apply_patch` в `command` лежит патч) и `cwd`.
- **Выход (Output/Report):**
  - **Разрешение:** код `0`; последняя строка stderr содержит вердикт `allow`.
  - **Ручное подтверждение:** только `project-json-shell-write` в Claude Code. Тело завершается кодом `3`, конверт отвечает кодом `0`, вердиктом `ask` и JSON `hookSpecificOutput.permissionDecision: "ask"` в stdout. Остальные отказы никогда не спрашивают.
  - **Блокировка:** код `2`, сообщение с префиксом `[reason_code]` в stderr и вердикт `block`. Коды: `hook-policy-changed`, `hook-policy-unparseable`, `project-json-shell-write`, `agent-config-edit`, `apply-patch-unparseable` (патч `apply_patch` не разбирается), `hook-policy-protected` (правка меняет `quality_metrics.mutation` или `.harness/mutation-waivers.json`, payload не разобран, в нём нет пути и команды или модуль не дал решения). Все коды зарегистрированы в `harness/orchestration/system_fields.v1.json` (`hook.reason_code`).
## Источник

[protect-hook-policy.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect-hook-policy.sh), [protect_hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_hook_policy.py), [pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py), [hook_response.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/hook_response.py)
