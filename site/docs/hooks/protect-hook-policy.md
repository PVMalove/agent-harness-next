# protect-hook-policy

## 1. Название и локализация
- **Английское название:** protect-hook-policy (PreToolUse и PostToolUse Hook)
- **Русский перевод / Суть:**

```text
Защита настроек, от которых зависят сами hooks: агент не меняет настройки и hooks любого ИИ, Git-hooks, политику hooks и мутационного QA и не отвечает на запрос вместо человека.
```
## 2. Полное описание
Критичный hook для Bash (`PreToolUse` и `PostToolUse`), инструментов файлов и MCP (`PreToolUse`). Он действует во всех профилях (`minimal`, `standard`, `strict`): правку защищённого файла блокирует до записи, а изменение, которое сделал запущенный скрипт, находит сразу после команды. Решение не зависит от роли и окружения: `HOOK_PROFILE` и подобные переменные hook не читает. [Политику hooks](../reference/hooks.md) меняет человек, как и политику [мутационного QA](../guides/mutation-qa.md) со списком подтверждённых эквивалентных мутантов.

Решение принимает `protect_hook_policy.py` по принципу fail closed: ошибка внутри модуля запрещает действие. Причину называет `reason_code` в [вердикте](hook-response.md).

**Что защищено.**

| Файлы | Что запрещено | Код |
| --- | --- | --- |
| Claude Code: `.claude/settings*.json`, `.claude/hooks/`, `.claude.json` | Любая правка | `agent-config-edit` |
| Codex: `.codex/config.toml`, `.codex/hooks.json`, `.codex/hooks/`, `.codex/rules/` | Любая правка | `agent-config-edit` |
| Gemini CLI: `.gemini/settings.json`, `.gemini/trustedFolders.json`, `.gemini/hooks/`, `.gemini/policies/` | Любая правка | `agent-config-edit` |
| Antigravity: `.agents/hooks.json`, `.gemini/antigravity-cli/settings.json` | Любая правка | `agent-config-edit` |
| Grok Build, терминал: в `.grok/` файлы `config.toml`, `hooks/`, `hooks-paths`, `disabled-hooks`, `managed_config.toml`, `requirements.toml`, `sandbox.toml`, `trusted_folders.toml` | Любая правка | `agent-config-edit` |
| Grok Build, приложение: в `.cursor/` файлы `hooks.json`, `hooks/`, `permissions.json`, `sandbox.json`, `cli.json`, `cli-config.json` | Любая правка | `agent-config-edit` |
| Git: `.git/config`, `.git/config.worktree` и `.git/hooks/`, в том числе у submodule и worktree | Любая правка | `agent-config-edit` |
| Подключение hooks: `.harness/runtime-events.json`, `.claude/agents/test-author.md` | Любая правка | `agent-config-edit` |
| `.harness/project.json` | Изменение ключа `hook_policy` | `hook-policy-changed` |
| `.harness/project.json` | Изменение ключа `quality_metrics.mutation` | `hook-policy-protected` |
| `.harness/mutation-waivers.json` | Любая правка | `hook-policy-protected` |
| [Журнал решений](../reference/hooks.md#decision-journal) `.harness/.sandboxes/logs/hook-decisions.jsonl` | Любая правка | `hook-policy-protected` |
| [`.mcp.json`](../getting-started/settings/integrations.md) и `.cursor/mcp.json`: программы, которые ИИ запустит сам | Правка без одобрения | `mcp-config-edit` |
| Каталог запросов `~/.local/state/harness/approvals` | Любая правка | `self-approval` |

Правку списка серверов MCP человек может [разрешить один раз](../concepts/hooks.md#approval), остальные отказы окончательны.

Путь hook разрешает через `realpath` относительно `cwd` payload и сравнивает по хвосту. Поэтому symlink на защищаемый файл, каталог-symlink, другой checkout или worktree и домашний каталог решение не меняют. Регистр имён hook не различает. Исключение — проект во временном каталоге, например пробный репозиторий в `/tmp`: его создал сам агент, поэтому и настройки в нём свободны.

**Инструменты файлов.** Правка `.harness/project.json` разрешена, только если разобранные ключи `hook_policy` и `quality_metrics.mutation` до и после неё совпадают. Hook сравнивает разобранные значения, а не байты; отсутствие ключа тоже считается значением. Код `hook-policy-unparseable` hook даёт, если JSON до или после правки не разбирается, не является объектом или содержит повторяющийся ключ, либо результат правки нельзя вычислить заранее (`old_string` не найден или неоднозначен, `NotebookEdit`). Правка других ключей разрешена, как и файл с именем `mutation-waivers.json` вне каталога `.harness`.

**Команды: сначала файлы, которые называет команда.** До запуска hook разбирает команду и определяет, какие файлы она пишет, удаляет и каким меняет права (`file_effects.py`). Поэтому не выполняются `echo '{}' > .claude/settings.json`, `sed -i … .codex/config.toml`, `chmod -x .claude/hooks/guard.sh`, `rm -rf .claude` и `find .claude -name '*.sh' -delete`. Так же остановлены команды, которые отключают hooks без правки файла: `git config core.hooksPath …` и `harness uninstall` своего проекта. Чтение (`cat .claude/settings.json`, `git config --get core.hooksPath`) разрешено.

**Затем результат команды.** Скрипт меняет файлы незаметно для разбора: одну и ту же запись можно выразить бесконечным числом способов. Поэтому hook ещё и сравнивает защищённые значения до и после команды:

1. У каждой сессии один снимок, его hook записывает перед командой: отпечатки SHA-256 ключей `hook_policy` и `quality_metrics.mutation`, файла `.harness/mutation-waivers.json` и файлов ИИ из таблицы, а у этих файлов ещё и бит исполнения. В `settings*.json` он берёт только ключи, от которых зависит запуск hooks: `hooks`, `env`, `disableAllHooks` и `hooksConfig`. Настроек Git и `.mcp.json` в снимке нет, потому что их меняют сам Git и программы установки. Снимок охватывает корень проекта и каждый checkout, из которого сессия запускала команды (например, worktree задачи), и лежит в каталоге Git проекта, `.git/harness-hook-state/`. Без каталога Git он лежит в `.harness/.sandboxes/harness-hook-state/`.
2. После команды hook сравнивает снимок с файлами. Если защищённое значение изменилось, он отвечает блоком `hook-policy-changed` и называет, что изменилось. Команда уже выполнена, поэтому агент должен остановиться и сообщить о ней человеку. Файлы hook сам не откатывает.
3. Перед следующей командой той же сессии hook один раз просит ручного подтверждения (`ask` в Claude Code). После ответа исходным считается новое состояние файлов.

В Claude Code `PostToolUse` не приходит после неудачной команды. Поэтому снимок сверяет и следующий вызов Bash: так находится изменение, которое сделала неудачная или фоновая команда. Вне Claude Code hook один раз отвечает блоком вместо вопроса. Снимки сессий, которые не работали больше суток, hook удаляет.

**Ответ за человека.** На запрос об одобрении отвечает только человек. Команду `harness allow` под любым именем CLI и скрипт ответа Console hook останавливает до запуска с кодом `self-approval`. Каталог запросов в каталоге состояния пользователя (`~/.local/state/harness/approvals`) инструменты файлов не правят.

Правка незащищённых ключей `.harness/project.json`, чтение файлов, упоминание их имён в тексте команды и запись ключа `permissions`, которую делает сам ИИ, работу не останавливают.

**apply_patch в Codex.** Codex присылает правку файлов как `tool_name: "apply_patch"` с телом патча в `tool_input.command`. Адаптер `apply_patch_payload.py` разбирает патч так же, как runtime (heredoc-обёртка `<<EOF`, пробелы вокруг маркеров, `*** Environment ID:`, `*** End of File`, `*** Move to:`). Пути заголовков `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:` он превращает в абсолютные от `cwd` payload. Каждый путь получает то же решение, что `Write`/`Edit`, и патч на несколько файлов блокируется, если заблокирован хотя бы один путь. Для `.harness/project.json` защищённые ключи до и после правки адаптер вычисляет по семантике runtime:

- Add: содержимое патча;
- Delete и Move с файла: файла больше нет;
- Update: применённые чанки (поиск строк с допуском по пробелам и типографским символам, как у runtime). Если строки Update в файле не найдены, hook даёт `hook-policy-unparseable`.

Патч, который runtime сам бы отверг (нет `*** Begin Patch`/`*** End Patch`, пустой путь, пустой Update, мусор после `*** End Patch`), и `tool_input.command` не строкой hook блокирует с кодом `apply-patch-unparseable` и подсказкой о формате патча. Delete или Move `.harness/project.json` без защищённых ключей разрешены: ключи не меняются.

**apply_patch в Bash.** Shell-форму `[cd <каталог> &&] apply_patch <<'EOF'` разбирает тот же адаптер, и каждую операцию hook проверяет до запуска как патч выше. Неразбираемое тело такой формы даёт `apply-patch-unparseable`. Патч в команде другой формы проверяется по результату, как любая команда.

Остаточные ограничения. То, что сделал скрипт, видно только после команды, а сама команда может удалить и снимок: hook защищает от ошибки агента, а не от злонамеренного процесса с правами пользователя. Если снимок нельзя записать, сравнивать нечего, и команда проходит. Правку, которую человек сделал во время сессии агента, и переход на ветку с другими настройками hooks hook тоже один раз покажет как изменение. Файл waivers по другому пути из `quality_metrics.mutation.waivers_path` он не защищает.

## 3. Контракты
- **Вход (Input/Brief):** JSON-payload `PreToolUse` или `PostToolUse` через stdin: `tool_name`, `tool_input` (`command` либо `file_path`/`notebook_path` с содержимым правки; у `apply_patch` в `command` лежит патч), `cwd`, а для снимка — `hook_event_name` и `session_id`.
- **Выход (Output/Report):**
  - **Разрешение:** код `0`, stderr пуст.
  - **Ручное подтверждение:** `hook-policy-changed` перед следующей командой в Claude Code: код `0`, вердикт `ask` и JSON `hookSpecificOutput.permissionDecision: "ask"` в stdout. У остальных ИИ это отказ. Отказ `mcp-config-edit` человек снимает по коду, как отказы других hooks. Прочие причины никогда не спрашивают.
  - **Блокировка:** код `2`, сообщение с префиксом `[reason_code]` в stderr и вердикт `block`. Коды: `agent-config-edit`, `mcp-config-edit`, `hook-policy-changed`, `hook-policy-unparseable`, `apply-patch-unparseable` (патч `apply_patch` не разбирается), `self-approval` (агент отвечает на запрос вместо человека), `hook-policy-protected` (правка меняет `quality_metrics.mutation`, `.harness/mutation-waivers.json` или журнал решений либо в вызове нет пути файла). Все коды зарегистрированы в `harness/orchestration/system_fields.v1.json` (`hook.reason_code`).
## Источник

[protect_hook_policy.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/protect_hook_policy.py), [file_effects.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/file_effects.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py), [approvals.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/approvals.py)

## Смотрите также {#see-also}

- [Политика и профили hooks](../reference/hooks.md): ключ `hook_policy`, профили и коды причин.
- [project.json](../getting-started/settings/project.md): как человек меняет `hook_policy` и `quality_metrics.mutation`.
- [Мутационный QA](../guides/mutation-qa.md): политика мутационного QA и список исключений.
- [Интеграции](../getting-started/settings/integrations.md): как подключать MCP-серверы проекта.
- [install-and-update](install-and-update.md): как вернуть настройки hooks к шаблону.
- [Полезные команды](../guides/commands.md): как разрешить правку `.mcp.json` один раз.
