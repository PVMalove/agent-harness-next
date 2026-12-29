# protect-hook-policy

## 1. Название и локализация
- **Английское название:** protect-hook-policy (PreToolUse и PostToolUse Hook)
- **Русский перевод / Суть:**

```text
Защита политики hooks и мутационного QA: запрет агенту менять ключи hook_policy и quality_metrics.mutation, файл .harness/mutation-waivers.json, настройки и каталоги hooks; изменение, которое сделала команда shell, останавливает работу до решения человека.
```
## 2. Полное описание
Критичный hook для Bash (`PreToolUse` и `PostToolUse`) и инструментов файлов (`PreToolUse`) (`Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `apply_patch` второго runtime). Он защищает политику hooks во всех профилях (`minimal`, `standard`, `strict`): правку инструментом файлов блокирует до записи, а изменение, которое сделала команда shell, находит сразу после неё. Решение не зависит от роли и окружения: `HOOK_PROFILE` и подобные переменные hook не читает. Политику hooks меняет человек (ADR 0024, раздел 1), как и политику мутационного QA со списком подтверждённых эквивалентных мутантов (ADR 0054).

Решение принимает `protect_hook_policy.py` по принципу fail closed. Действие проходит, только если модуль вернул код `0` и слово `allow`. Если Python нет, модуль вернул другой код или скопирован не полностью, hook возвращает код `2`. Через конверт `hook_response.py` hook отвечает вердиктом с `hook_id` `protect-hook-policy` и одним из `reason_code`, который сценарий называет префиксом `[reason_code]` в первой строке stderr.

**Инструменты файлов.** Путь из `file_path`/`notebook_path` hook разрешает через `realpath` относительно `cwd` payload и сравнивает по хвосту. Поэтому symlink на защищаемый файл, каталог-symlink, другой checkout или worktree решение не меняют. Регистр имён hook не различает.
- `.claude/settings*.json`, `.codex/hooks.json` и всё внутри каталогов `.claude/hooks` и `.codex/hooks`: блок с кодом `agent-config-edit`.
- `.harness/project.json`: правка разрешена, только если разобранный ключ `hook_policy` до и после неё совпадает. Hook сравнивает разобранные значения, а не байты; отсутствие ключа тоже считается значением. Если ключ добавлен, изменён или удалён, hook блокирует с кодом `hook-policy-changed`. Код `hook-policy-unparseable` hook даёт, если JSON до или после правки не разбирается, не является объектом или содержит повторяющийся ключ, либо результат правки нельзя вычислить заранее (`old_string` не найден или неоднозначен, `NotebookEdit`). Ключ `quality_metrics.mutation` hook сравнивает так же, но его изменение блокирует с кодом `hook-policy-protected`. Правка других ключей разрешена.
- `.harness/mutation-waivers.json`: создание, правка и удаление блокируются с кодом `hook-policy-protected`. Одноимённый файл вне каталога `.harness` инструменты файлов правят свободно.

**Bash: проверяется результат команды, а не её текст.** Одну и ту же запись в shell можно выразить бесконечным числом способов, поэтому hook команду не разбирает. Он сравнивает защищённые значения до и после неё:

1. У каждой сессии один снимок, его hook записывает перед командой: отпечатки SHA-256 ключей `hook_policy` и `quality_metrics.mutation`, файла `.harness/mutation-waivers.json`, файлов `.codex/hooks.json` и `.agents/hooks.json`, ключей `hooks`, `env` и `disableAllHooks` в `.claude/settings*.json` и каждого файла каталогов `.claude/hooks` и `.codex/hooks`, а у этих файлов ещё и бит исполнения. Снимок охватывает корень проекта и каждый checkout, из которого сессия запускала команды (например, worktree задачи), и лежит в каталоге Git проекта, `.git/harness-hook-state/`. Без каталога Git он лежит в `.harness/.sandboxes/harness-hook-state/`.
2. После команды hook сравнивает снимок с файлами. Если защищённое значение изменилось, он отвечает блоком `hook-policy-changed` и называет, что изменилось. Команда уже выполнена, поэтому агент должен остановиться и сообщить о ней человеку. Файлы hook сам не откатывает.
3. Перед следующей командой той же сессии hook один раз просит ручного подтверждения (`ask` в Claude Code). После ответа исходным считается новое состояние файлов.

`PostToolUse` не приходит после неудачной команды, а в Codex, Gemini и Antigravity hook на это событие не подключён. Поэтому снимок всегда сверяет следующий вызов Bash: так находится и изменение, которое сделала неудачная или фоновая команда. Вне Claude Code hook один раз отвечает блоком вместо вопроса. Снимки сессий, которые не работали больше суток, hook удаляет.

Правка незащищённых ключей `.harness/project.json`, ключ `permissions` в настройках, чтение файлов и упоминание их имён в тексте команды работу не останавливают.

**apply_patch второго runtime.** Второй runtime присылает правку файлов как `tool_name: "apply_patch"` с телом патча в `tool_input.command`. Адаптер `apply_patch_payload.py` разбирает патч так же, как runtime (heredoc-обёртка `<<EOF`, пробелы вокруг маркеров, `*** Environment ID:`, `*** End of File`, `*** Move to:`). Пути заголовков `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:` он превращает в абсолютные от `cwd` payload. Каждый путь получает то же решение, что `Write`/`Edit`, и патч на несколько файлов блокируется, если заблокирован хотя бы один путь. Для `.harness/project.json` защищённые ключи до и после правки адаптер вычисляет по семантике runtime:

- Add: содержимое патча;
- Delete и Move с файла: файла больше нет;
- Update: применённые чанки (поиск строк с допуском по пробелам и типографским символам, как у runtime). Если строки Update в файле не найдены, hook даёт `hook-policy-unparseable`.

Патч, который runtime сам бы отверг (нет `*** Begin Patch`/`*** End Patch`, пустой путь, пустой Update, мусор после `*** End Patch`), и `tool_input.command` не строкой hook блокирует с кодом `apply-patch-unparseable` и подсказкой о формате патча. Delete или Move `.harness/project.json` без защищённых ключей разрешены: ключи не меняются.

**apply_patch в Bash.** Shell-форму `[cd <каталог> &&] apply_patch <<'EOF'` разбирает тот же адаптер, и каждую операцию hook проверяет до запуска как патч выше. Неразбираемое тело такой формы даёт `apply-patch-unparseable`. Патч в команде другой формы проверяется по результату, как любая команда.

Остаточные ограничения. Изменение через shell видно только после команды, а сама команда может удалить и снимок: hook защищает от ошибки агента, а не от злонамеренного процесса с правами пользователя. Если снимок нельзя записать, сравнивать нечего, и команда проходит. Правку, которую человек сделал во время сессии агента, и переход на ветку с другими настройками hooks hook тоже один раз покажет как изменение. Файл waivers по другому пути из `quality_metrics.mutation.waivers_path` он не защищает.

## 3. Контракты
- **Вход (Input/Brief):** JSON-payload `PreToolUse` или `PostToolUse` через stdin: `tool_name`, `tool_input` (`command` либо `file_path`/`notebook_path` с содержимым правки; у `apply_patch` в `command` лежит патч), `cwd`, а для снимка — `hook_event_name` и `session_id`.
- **Выход (Output/Report):**
  - **Разрешение:** код `0`; последняя строка stderr содержит вердикт `allow`.
  - **Ручное подтверждение:** только `hook-policy-changed` перед следующей командой Bash в Claude Code. Тело завершается кодом `3`, конверт отвечает кодом `0`, вердиктом `ask` и JSON `hookSpecificOutput.permissionDecision: "ask"` в stdout. Остальные отказы никогда не спрашивают.
  - **Блокировка:** код `2`, сообщение с префиксом `[reason_code]` в stderr и вердикт `block`. Коды: `hook-policy-changed`, `hook-policy-unparseable`, `agent-config-edit`, `apply-patch-unparseable` (патч `apply_patch` не разбирается), `hook-policy-protected` (правка меняет `quality_metrics.mutation` или `.harness/mutation-waivers.json`, payload не разобран, в нём нет пути и команды или модуль не дал решения). Все коды зарегистрированы в `harness/orchestration/system_fields.v1.json` (`hook.reason_code`).
## Источник

[protect-hook-policy.sh](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect-hook-policy.sh), [protect_hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_hook_policy.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py), [hook_response.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/hook_response.py)
