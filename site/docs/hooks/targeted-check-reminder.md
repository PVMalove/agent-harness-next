# targeted-check-reminder: напоминание о targeted-проверках

## 1. Название и локализация

- **Исходный хук:** [`targeted-check-reminder`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)
- **Русский перевод:** напоминание в конце хода роли отчитать targeted-проверки brief.

## 2. Полное описание

Hook напоминает [роли](../backend-orchestration.md), что после последнего отчёта менялись файлы, а точечные
проверки не отчитаны. Он только предупреждает и работает на двух событиях:

- **`PreToolUse(Write|Edit|MultiEdit|NotebookEdit)`.** Hook ведёт журнал касаний операции и отвечает `allow` без вывода.
  Запись `t-<sha256(realpath)[:32]>.json` содержит путь, корень checkout и вид: `report` для записи в
  `.harness/.sandboxes/scratch/inbox/*.json` (`report_staging_path`), `touch` для остального. Hook
  создаёт запись через `O_EXCL` один раз и больше её не меняет.
- **`Stop` и `SubagentStop`.** Это конец хода роли. Главный агент (coordinator, внешний worker)
  заканчивает ход событием `Stop`, роль-субагент in-process заканчивает его событием `SubagentStop`.
  Изменениями hook считает существующие файлы журнала, кроме путей под `.harness/` и `docs/tasks/` и
  самих отчётов. Если изменений нет или последний отчёт операции новее всех изменений по `mtime`, hook
  молчит. Иначе он выдаёт `warn` с кодом `targeted-checks-unreported` и stdout
  `{"systemMessage": "<текст>"}`. В тексте стоят число файлов, worktree и требование отчитать
  targeted-проверки brief в `checks_run`.

Hook никогда не продолжает ход. У `Stop` и `SubagentStop` он не отвечает `decision: block`, кодом `2`
или `additionalContext`, а при `stop_hook_active: true` отвечает `allow` без вывода. Поэтому цикла
нет. Hook не запускает тесты, `make` и `git`: он только делает `stat` файлов журнала.

- **[Профили](../reference/hooks.md).** В `minimal` hook не работает: тело не запускается, журнал не пишется. В `standard` и
  `strict` hook ведёт журнал и напоминает.
- **Дедупликация.** Предмет напоминания состоит из отсортированного состояния
  `(путь, mtime_ns, размер)` изменённых файлов и `mtime_ns` последнего отчёта. Повторный `Stop` без
  новых изменений молчит. Новая правка или новый отчёт меняют digest и дают новое напоминание.

### Хранилище операции

Состояние трёх hooks ChangeImpact лежит в `<проект>/.harness/.sandboxes/hook-events/<operation_id>/`.
Корень проекта hook берёт по расположению модуля (`.claude/hooks/` проекта). Каталог gitignored и
одноразовый. В каталоге операции лежат маркеры уведомлений `n-<key>.json` и журнал касаний
`t-<key>.json`. Блокировок и read-modify-write нет: каждый файл hook создаёт через `O_EXCL`, поэтому
поведение одинаково на Linux и Windows. Размер хранилища ограничен:

- не больше 64 каталогов операций; при создании нового hook удаляет самые старые по `mtime`;
- не больше 2048 файлов в операции; дальше hook новых записей не создаёт и молча отвечает `allow`.

Имена файлов состоят только из hex. Временные каталоги `/tmp` и `fcntl` hook не использует.

<span id="runtime"></span>

### Другие ИИ {#other-ai}

Конец хода есть у всех ИИ, а завершение субагента — у Claude Code, Codex и Grok Build
([таблица событий](../concepts/hooks.md#core)). Antigravity и приложение Grok Build не показывают человеку
сообщение hook в конце хода, поэтому там напоминание остаётся только в stderr hook.

Codex, а с некоторыми моделями и `grok` присылают правку патчем `apply_patch`. Журнал получает пути из
тела патча, включая обе стороны переименования.
При завершении хода hook ищет касания по тому же `session_id` и, для субагента, `agent_id`.

## 3. Контракт

- **Вход:** JSON события в stdin: `session_id`, `agent_id` (у субагента), `hook_event_name`.
  У `PreToolUse` есть `cwd` и `tool_input.file_path`, `tool_input.notebook_path` (`NotebookEdit`) или
  патч в `tool_input.command`. Shell-вызов `apply_patch <<'EOF'` через `Bash` в журнал не попадает.
  У `Stop` и `SubagentStop` есть `stop_hook_active`.
- **Выход:** всегда код `0`. Напоминание состоит из `systemMessage` в stdout, первой строки stderr
  `[targeted-checks-unreported] <текст>` и вердикта `warn` с полем `evidence_ref`. Остальные
  вызовы получают `allow` без stdout. Внутренняя ошибка даёт `warn` `internal-error` с пустым stdout,
  чтобы частичный вывод не сломал протокол `Stop` в Codex.

## Источник

[change_impact_hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)

## Смотрите также {#see-also}

- [Запуск и отчёты](../guides/orchestration/run.md): отчёт роли и поле `checks_run`.
- [Верификация](../getting-started/settings/orchestration/verification.md): какие проверки попадают в brief.
- [impact-first-touch](impact-first-touch.md): предупреждение о рискованном пути в той же операции.
- [Политика и профили hooks](../reference/hooks.md): в каких профилях работает напоминание.
