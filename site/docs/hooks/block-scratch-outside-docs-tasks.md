# block-scratch-outside-docs-tasks

## 1. Название и локализация
- **Английское название:** Block Scratch Outside Docs Tasks
- **Русский перевод / Суть:**

```text
Инструменты правки пишут только внутри проекта, а тела PR и комментариев — только в свой каталог
```
## 2. Полное описание
Хук срабатывает перед записью или правкой файла (`PreToolUse(Write/Edit)`) и следит, чтобы агент хранил [артефакты](../agents/artifacts.md) по правилам `.harness/instructions/artifacts.md` и `.harness/instructions/git-workflow.md`: черновики задач в `docs/tasks/`, тела PR и комментариев в `.harness/.sandboxes/pr_body/`.

Как хук решает:
1. Хук читает JSON из stdin и JSON-парсером берёт `tool_input.file_path`. Windows-разделители он приводит к `/` до проверки. Путь вне проекта (`CLAUDE_PROJECT_DIR`) хук блокирует с сообщением, что путь вышел за пределы проекта. Исключение: память самого ИИ. Где она лежит, называет его адаптер: у Claude Code это `<CLAUDE_CONFIG_DIR или ~/.claude>/projects/<slug>/memory/`. Если `CLAUDE_PROJECT_DIR` — связанный [worktree](../concepts/worktrees.md), хук также пропускает `.json`-файл прямо в `.harness/.sandboxes/scratch/inbox/` основной копии: туда внешний воркер пишет отчёт роли. Основную копию хук находит через файл `.git` worktree и его `commondir`. Если путь не удаётся разрешить или в payload нет `tool_input.file_path`, хук тоже блокирует.
2. Если имя файла содержит `pr-body`, `pr-comment` или `issue-comment`, а суффикс у него `.md`, `.markdown`, `.txt` или никакого, это тело PR или комментария. Исходники с таким именем (`pr-comment.yml`, `src/pr-body.ts`) — обычные файлы проекта. Для тела:
   - хук разрешает запись только прямо в каталог публикационных файлов `.harness/.sandboxes/pr_body/` (например, `.harness/.sandboxes/pr_body/pr-body-<issue>-<slug>.md`) и блокирует любой другой путь, включая `docs/tasks/`. После успешной отправки через `gh`/`glab` агент удаляет файл; если отправка не удалась, файл остаётся для повторной попытки.
   - Любой другой файл в `.harness/.sandboxes/pr_body/` хук блокирует.
3. Для остальных файлов (рабочие файлы, черновики, спецификации):
   - Привязанный scratchpad сессии разрешён: `.harness/.sandboxes/scratch/sessions/<session_id>/scratchpad/`. Запись туда проходит, только если `<session_id>` в пути совпадает с `session_id` из входного JSON и подходит под `[A-Za-z0-9][A-Za-z0-9_-]{0,127}`. Путь другой сессии хук блокирует. Scratchpad, который runtime сам выдаёт сессии вне проекта (`<temp>/claude-<uid>/<project>/<session_id>/scratchpad/`), разрешён, если `<session_id>` в пути совпадает с `session_id` из входного JSON. Короткую форму того же каталога `<temp>/claude-<uid>/s/<номер>/scratchpad/` хук узнаёт только по виду пути: номер не равен `session_id`, поэтому сессию по нему не проверить. Тело PR или комментария нельзя писать ни в одну из этих форм, а остальной системный temp по-прежнему закрыт.
   - Путь внутри связанного worktree проекта (каталог с файлом `.git`) хук проверяет относительно корня этого worktree: его `docs/tasks/` и `.harness/.sandboxes/pr_body/` разрешены так же, как в основной копии.
   - Блок тела PR или комментария не в своём каталоге или с неверным именем несёт код `pr-body-location` и запись FMEA; остальные блоки пути — код `scratch-location`.
   - Остальные каталоги проекта разрешены, в том числе `tmp` и `scratchpad`: временным считается только каталог системы, а он лежит вне проекта.
4. Codex присылает правку как `apply_patch`: патч лежит в `tool_input.command`. Правило разбирает его так же, как сам Codex, и проверяет каждый путь из заголовков `*** Add File:`, `*** Update File:`, `*** Delete File:`, `*** Move to:`. Патч на несколько файлов запрещается, если запрещён хотя бы один путь. Патч, который нельзя разобрать, правило запрещает с причиной `[apply-patch-unparseable]` и подсказкой о формате. Shell-вызов `apply_patch <<'EOF'` правило не проверяет: оно подключено только к инструментам правки файлов.
5. Если ни одно условие блокировки не сработало, хук разрешает операцию.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова инструмента через stdin, в том числе `tool_input.file_path` и `session_id`.
- **Выход (Output/Report):** код `0` разрешает вызов инструмента. Код `2` блокирует его, а в stderr хук пишет нарушенное правило из документации. В вердикте блок получает `reason_code` `scratch-location`, а неразбираемый патч `apply_patch` получает `apply-patch-unparseable`.
## Источник

[scratch_location.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/scratch_location.py), [apply_patch_payload.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/apply_patch_payload.py)

## Смотрите также {#see-also}

- [Артефакты и черновики](../agents/artifacts.md): где хранить черновики, brief и тела PR.
- [protect-files](protect-files.md): что запрещено командам вне проекта.
- [/to-pull-requests](../skills/to-pull-requests.md): кто пишет файл с телом PR и удаляет его.
- [Worktrees](../concepts/worktrees.md): как устроены рабочие каталоги задач.
