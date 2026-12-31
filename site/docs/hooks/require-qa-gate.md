# require-qa-gate

## 1. Название и локализация
- **Английское название:** require-qa-gate
- **Русский перевод / Суть:**

```text
Блокировка создания PR/MR без успешного прохождения QA
```
## 2. Полное описание
Хук `PreToolUse(Bash)` блокирует `gh pr create` (создание pull request), `glab mr create` и POST `glab api` на `projects/<project-id>/merge_requests` (создание merge request), если checkout публикуемой ветки ещё не прошёл навык [`qa-gate`](../skills/qa-gate.md).

Хук читает команду Bash из stdin. Если разобранная команда запускает `gh pr create` или `glab mr create`, их алиас `gh pr new`/`glab mr new` либо POST `glab api` на `merge_requests`, хук находит checkout публикуемой ветки и вычисляет хэш его состояния: хэш HEAD и хэш изменений `git diff HEAD`. Затем он сверяет его с маркером `.claude/.qa-gate/passed` в этом checkout. Маркер записывает навык `qa-gate`, когда все проверки прошли. Если маркера нет или он не совпадает с текущим состоянием, хук прерывает команду и просит запустить `qa-gate`. Если команда не создаёт PR/MR или проверка прошла, хук завершается кодом `0`.

Вместо маркера хук принимает accepted QA-evidence coordinator оркестрации. Он запрашивает `qa evidence` у `.harness/orchestration/coordinator.py` основного worktree для тикета из `issue-<N>` в имени ветки и для `HEAD` checkout. Хук ничего не пишет в ledger. Но сам CLI на время чтения берёт блокировку ledger, поэтому хук ждёт его не дольше 60 секунд. Если coordinator занят или недоступен, остаётся прежний блок. Хук принимает evidence при всех условиях:

- CLI подтвердил решение `accept`, неизменность отчёта и совпадение `candidate_commit` с `HEAD`;
- в отчёте `outcome: completed`, а каждая команда [`qa_gate_commands`](../getting-started/settings/project.md) имеет `result: pass`;
- `git diff HEAD` пуст.

Команды отчёта хук сверяет со строками `qa_gate_commands` буквально. QA lane выполняет `verification_commands` dispatch, и если они отличаются от `qa_gate_commands`, evidence не подходит и остаётся путь с маркером. Отчёты failed, unaccepted и `blocked`, другой SHA, грязное дерево и отсутствие coordinator тоже оставляют путь с маркером. Поэтому [`/fast-implement`](../guides/fast-implement.md) и работа вне оркестрации работают как прежде.

Ветку хук берёт из аргументов самой create-команды. Флаги других команд той же строки, например `git commit -s`, веткой не считаются:
- `gh pr create`: `--head <ветка>`, `--head=<ветка>` или короткий `-H <ветка>`, `-H<ветка>`, `-H=<ветка>` (в том числе в группе флагов, `-dH <ветка>`); префикс `owner:` хук отбрасывает;
- `glab mr create`: `-s <ветка>`, `-s<ветка>`, `-s=<ветка>`, `--source-branch <ветка>`, `--source-branch=<ветка>`, в том числе в группе коротких флагов (`-fs <ветка>`). Флаг glab `-H`/`--head` задаёт репозиторий (`OWNER/REPO`), а не ветку, и хук его не учитывает;
- `glab api` с POST на `projects/<project-id>/merge_requests` (явный `-X POST`/`--method POST` или поле `-f`/`-F` без другого метода): значение поля `source_branch=<ветка>`; без этого поля ветку не определить, и хук блокирует вызов. Комментарии `merge_requests/<n>/notes`, а также GET, PUT и другие методы MR не создают;
- без флага ветки хук проверяет самый глубокий checkout проекта, который содержит `cwd` из payload, то есть текущую ветку.

Найденной ветке должен соответствовать ровно один checkout проекта, иначе хук блокирует вызов.

Создание PR/MR хук распознаёт по разобранной команде, а не по тексту. Проверку запускает только simple command, которая выполняет `gh pr create`/`gh pr new`, `glab mr create`/`glab mr new` или POST `glab api` на `merge_requests`, в том числе внутри `bash -c`, цепочек `&&`, подстановок `$(…)` и текста, переданного оболочке (`echo … | bash`). Тот же текст как аргумент `grep`, `rg` или `echo`, в теле heredoc, которое программа читает как данные, в сообщении коммита или в коде `python -c` проверку не запускает. Команду с незакрытой кавычкой хук пропускает: её не выполнит и сам Bash. Запрет merge в [block-pr-merge](block-pr-merge.md) на это распознавание не влияет. Хук блокирует и неоднозначные случаи:

- команда создаёт PR из нескольких разных веток;
- имя ветки команда вычислит только при запуске (`--head "$BRANCH"` без известного значения).

Любая ошибка хука даёт код `2`, в том числе отсутствующий, неполный или синтаксически повреждённый `pr_commands.py` рядом с хуком.
## 3. Контракты
- **Вход (Input/Brief):** JSON вызова Bash через stdin: команда и `cwd`. Текущее состояние Git (HEAD и незакоммиченные изменения) в checkout публикуемой ветки.
- **Выход (Output/Report):** код `0` разрешает команду. Код `2` и сообщение в `stderr` блокируют её.
## Источник

[qa_gate_state.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/qa_gate_state.py), [pr_commands.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/pr_commands.py)

## Смотрите также {#see-also}

- [QA gate и Release Gate](../guides/qa-gate.md): чем QA gate отличается от Release Gate и какие команды он запускает.
- [Скилл qa-gate](../skills/qa-gate.md): скилл, который проходит проверку и ставит маркер.
- [project.json](../getting-started/settings/project.md): список `qa_gate_commands`.
- [record-qa-gate-pass](record-qa-gate-pass.md): как записывается маркер.
- [Чистый QA](../guides/orchestration/qa.md): откуда берётся QA evidence coordinator-а.
- [/to-pull-requests](../skills/to-pull-requests.md): что происходит после пройденного QA.
