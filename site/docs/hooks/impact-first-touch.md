# impact-first-touch: первое касание рискованного пути

## 1. Название и локализация

- **Исходный хук:** [`impact-first-touch`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py)
- **Русский перевод:** предупреждение о первом касании рискованного пути в операции.

## 2. Полное описание

Hook `PreToolUse(Write|Edit|MultiEdit|NotebookEdit)` только предупреждает. Он читает
`tool_input.file_path` (у `NotebookEdit` — `tool_input.notebook_path`) и предупреждает, когда агент в операции впервые правит путь, влияние которого
ChangeImpact не вычисляет по [графу импортов](../concepts/repo-map.md). Это конфиг сборки и проверок (`pyproject.toml`,
`uv.lock`, `Makefile`, `conftest.py`, `.github/*`, `scripts/verify.py`, `scripts/verification/*`) или
каталог capabilities и skills (`harness/CAPABILITIES.json`, `skills/*`). Набор совпадает с причинами
`build-config-changed` и `capabilities-or-skills-changed`, по которым ChangeImpact требует полной
проверки. Причина `non-python-file` в набор не входит, иначе рискованной стала бы каждая правка
документа.

Hook сравнивает путь после `realpath` относительно ближайшего вверх каталога с `.git` (каталога или
файла worktree), в posix-форме. На Windows сравнение не учитывает регистр. Путь вне git-checkout hook
пропускает без предупреждения.

Предупреждение получает модель: stdout содержит
`{"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": "<текст>"}}` без
`permissionDecision`, поэтому поток разрешений не меняется. Hook никогда не блокирует.

- **[Профили](../reference/hooks.md).** В `minimal` hook не работает: ядро отвечает `allow`, тело не запускается и
  состояние не пишется. В `standard` и `strict` hook даёт `warn` с кодом `risky-path-first-touch`.
- **Дедупликация.** Hook предупреждает один раз на путь в операции: это и есть первое касание, и
  повторная правка того же пути новых предупреждений не даёт. Операция означает прогон агента:
  `operation_id` равен первым 32 hex от sha256 массива `["hook-operation", session_id, agent_id или ""]`.
  Роль-субагент, внешний worker и coordinator получают разные операции. Новый dispatch,
  developer-retry и повтор роли получают новую операцию и новое предупреждение. Маркер `n-<key>.json`
  hook создаёт через `O_EXCL`, поэтому из параллельных вызовов предупреждает ровно один. Маркер
  служит и evidence-записью: его путь стоит в `evidence_ref` вердикта. Хранилище и его границы описаны
  в [targeted-check-reminder](targeted-check-reminder.md).
- **Внутренняя ошибка.** Нечитаемый JSON, нет `session_id` или пути правки, сбой
  хранилища и любое исключение дают `warn` `internal-error` с кодом `0` и пустым stdout. Зависшую
  проверку обрывает сторож ядра за 5 секунд до срока ИИ ([hook-response](hook-response.md)).
- **Codex.** Хук получает нативный `apply_patch` и сверяет пути из тела патча.
- **Ограничение Codex.** Shell-вызов `apply_patch <<'EOF'` через инструмент `Bash` хук не видит: hooks ChangeImpact к `Bash` не подключены, такой патч разбирает только критический [protect-hook-policy](protect-hook-policy.md). Рискованный путь из такого патча проверяют review и QA.

## 3. Контракт

- **Вход:** JSON события `PreToolUse` в stdin: `session_id`, `agent_id` (у субагента),
  `hook_event_name`, `tool_name`, `tool_input.file_path` (у `NotebookEdit` — `tool_input.notebook_path`), `cwd`. Профиль hook берёт только из
  `hook_policy` в `.harness/project.json`.
- **Выход:** всегда код `0`. При первом касании рискованного пути hook пишет `additionalContext` в
  stdout и `[risky-path-first-touch] <текст>` первой строкой stderr. Последняя строка stderr содержит
  вердикт ядра, его поле `evidence_ref` указывает на маркер. Остальные вызовы получают `allow` без stdout.
- **Состояние:** `.harness/.sandboxes/hook-events/<operation_id>/n-<key>.json`. Hook не запускает
  тесты, `make` и `git`.

## Источник

[change_impact_hooks.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/change_impact_hooks.py),
[change_impact.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/repo_map/change_impact.py)

## Смотрите также {#see-also}

- [Repo Map](../concepts/repo-map.md): граф импортов, по которому считается влияние.
- [sensitive-path-recheck](sensitive-path-recheck.md): более строгая проверка в профиле `strict`.
- [Верификация](../getting-started/settings/orchestration/verification.md): как влияние изменения определяет состав проверок.
- [Политика и профили hooks](../reference/hooks.md): как включить другой профиль.
