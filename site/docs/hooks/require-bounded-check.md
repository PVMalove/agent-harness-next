# require-bounded-check: ограниченный вывод проверок

## 1. Название и локализация

- **Исходный хук:** [`require-bounded-check`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/bounded_check.py)
- **Русский перевод:** требование ограниченного вывода полного тестового прогона.

## 2. Полное описание

Хук `PreToolUse(Bash)` не даёт запустить полный тестовый прогон без обёртки
[`qa-gate/scripts/test_summary.py`](../skills/qa-gate.md). Обёртка сокращает и очищает вывод, прежде чем он попадёт в
историю сессии. Хук читает команду из входного JSON. Если в проекте нет `.harness/project.json`,
хук ничего не блокирует. Если конфиг есть, хук проверяет команды из [`qa_gate_commands`](../getting-started/settings/project.md), полный
`pytest` и полный `python -m unittest`. Команда, в тексте которой есть `test_summary.py`, проходит.

Без обёртки проходят:

- **Вывод, который ограничивает сама команда.** Прогон идёт в конвейер с `tail`, `head`, `wc`, `grep`,
  `rg`, `sed -n` или `awk` с условием (`make lint 2>&1 | tail -15`) либо его stdout перенаправлен в
  файл (`make lint > lint.log 2>&1`). `tail -n +1`, `grep -v`, `sed` без `-n`, `tee` без следующего
  ограничителя, `/dev/stdout` и перенаправление одного stderr вывод не ограничивают. Каждый прогон
  команды хук проверяет отдельно: `make lint | tail -5; make lint` блокируется. Ограничитель может
  стоять и после цикла, `if` или скобок, внутри которых идёт прогон: `{ make lint; } | tail -15`.
- **Точечный прогон.** `pytest`, которому названы только файлы тестов (`*.py`) или node ID `::` и ни
  одного каталога, и `unittest` с полным dotted-путём теста. Значение опции (`--ignore`, `--deselect`,
  `--cov`, `--rootdir`) целью не считается.
- **Команда без прогона.** `pytest --version`, `pytest --help`, список тестов `pytest --co` и
  `make -n`, который только печатает команды.

Хук запускает Python в изолированном режиме (`-I`), поэтому модуль из текущего каталога с именем
модуля стандартной библиотеки (`ast.py`, `json.py`) на его решение не влияет.

Упоминание имени хук запуском не считает, в том числе в `pip install pytest`, `uv add pytest`,
`pgrep -f pytest` и `command -v pytest`. Общий разбор `shell_parser.py` сохраняет границы
аргументов и разбирает простые команды, вложенные оболочки и исполняемые подстановки. Поэтому хук
пропускает текст DoD в `gh issue create --body`, описание `glab issue create`, сообщение
`git commit`, аргументы `echo`/`printf` и команд чтения, комментарии и буквальный текст heredoc.
Настоящий запуск через `bash -c`, `eval`, `timeout`, `find -exec`, `$(...)`, обратные кавычки,
process substitution или heredoc оболочки хук блокирует. Команду с незакрытой кавычкой, которую
не выполнит и сам Bash, и код интерпретатора (`python -c "import pytest; pytest.main()"`) хук пропускает.

Хук поведенческий: в профиле `minimal` [ядро hooks](hook-response.md) понижает его
блокировку до предупреждения.

## 3. Контракт

- **Вход:** команда Bash в stdin и `.harness/project.json` целевого проекта. Для разбора нужны
  Python 3.9+ и соседний `shell_parser.py`. Если конфиг есть, а Python или модуль дали ошибку, хук
  возвращает код `2`, а вердикт называет причину `hook-check-crashed`, а не `unbounded-check`.
- **Выход:** код `0` для разрешённого вызова. Для полного прогона без обёртки код `2` и команда
  исправления в stderr.

## Смотрите также {#see-also}

- [Скилл qa-gate](../skills/qa-gate.md): скилл с обёрткой `test_summary.py`.
- [Context Package](../concepts/context.md): почему длинный вывод вредит сессии.
- [project.json](../getting-started/settings/project.md): откуда hook берёт `qa_gate_commands`.
- [run-test](run-test.md): изолированный запуск одного теста.
- [Политика и профили hooks](../reference/hooks.md): как профиль `minimal` меняет решение.
