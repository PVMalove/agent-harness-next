# test-author-guard.py: scoped guard субагента test-author

## 1. Название и локализация

- **Исходный скрипт:** [`harness/project/hooks/test-author-guard.py`](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/test-author-guard.py)
- **Русский перевод:** защитный hook субагента тест-автора.

## 2. Полное описание

`test-author-guard.py` ограничивает субагента test-author тестовой зоной и запуском одного теста.
Это hook события `PreToolUse` для `Write`, `Edit` и `Bash`, но в `settings.local.json` его нет:
установка копирует его в `.claude/hooks/`, а подключает только frontmatter агента
`.claude/agents/test-author.md`. Поэтому guard действует только на вызовы субагента test-author.
Project-wide hooks (`block-scratch-outside-docs-tasks`, `require-bounded-check` и остальные)
остаются в силе и срабатывают так же, как для любого агента.

Guard разрешает ровно три вида вызовов:

- `Write` и `Edit`: путь после нормализации лежит внутри [`test_paths`](../getting-started/settings/test-author.md). Symlink, ведущий за пределы
  зоны, и пути под `.git`, `.harness`, `.agents`, `.claude`, `.codex`, `.cursor`, `.gemini`, `.grok` guard отклоняет;
- `apply_patch` в Codex: каждый путь патча из заголовков `*** Add File:`,
  `*** Update File:`, `*** Delete File:` и `*** Move to:` (абсолютный от `cwd` payload, разбор
  адаптера `apply_patch_payload.py`) проходит ту же проверку, что путь `Write`/`Edit`. Патч, в
  котором хотя бы один путь вне `test_paths`, получает `write_outside_test_paths`, а неразбираемый
  патч получает `patch_unparseable` с подсказкой о формате патча;
- `Bash`: один вызов [`.claude/hooks/run-test.sh <test-id>`](run-test.md) или
  `.claude/hooks/run-test.sh <test-id> --mutant-ref <finding_ref>` (допускается эквивалентный вызов
  через доверенный системный `bash`). Shell-метасимволы, `--probe`, другие аргументы и другие команды
  guard отклоняет, а ссылка неверного формата получает `mutant_ref_invalid`.

Остальные инструменты получают отказ `tool_not_allowed`. Если payload пришёл от другого агента
(`agent_type` не `test-author`), guard молча пропускает вызов, и маршрут developer и остальных
агентов не меняется.

**Diff-guard Python- и C#-тестов.** Правку существующего файла `.py` guard сравнивает с версией на
диске по синтаксическому дереву, а файла `.cs` — строгим лексером и структурным парсером из
`.harness/health/isolated_runner_csharp.py`. Guard отклоняет правку, если она ослабляет тесты:

- `test_function_removed`: пропала тестовая функция, метод `test*`, класс `Test*` (Python) или
  тестовый метод/тип C# с атрибутами xUnit, NUnit или MSTest (`[Fact]`, `[Theory]`, `[Test]`,
  `[TestCase]`, `[TestMethod]`, `[DataTestMethod]`, `[TestFixture]`, `[TestClass]` и др.), в том
  числе при удалении и переносе файла патчем;
- `assertion_removed`: в методе или функции стало меньше проверок. В Python считаются `assert`,
  вызовы `assert*`, `raises`, `warns` и `fail` (`assert` с константой не считается). В C# считаются
  `Assert.*`, `ClassicAssert.*`, `StringAssert.*`, `CollectionAssert.*`, `FileAssert.*`,
  `DirectoryAssert.*`, `Debug`/`Trace`/`Contract.Assert`, хелперы `Assert*`, цепочки
  FluentAssertions/AwesomeAssertions `.Should()...`, Shouldly, mock-проверки (`.Verify*`,
  `.Received`, `.DidNotReceive`) и `[ExpectedException]`; тривиальные `Assert.True(true)`,
  `Assert.IsTrue(true)`, `Assert.False(false)`, `Assert.IsFalse(false)` и `Assert.Pass` не считаются;
- `parameter_case_removed`: из `parametrize`, `fixture(params=…)` (Python) или из атрибутов C#
  `[InlineData]`, `[TestCase]`, `[DataRow]`, `[MemberData]`, `[TestCaseSource]`, `[DynamicData]`,
  `[ClassData]`, `[Values]`, `[Range]` (включая литеральные элементы источника в том же классе) пропал
  или изменился случай;
- `test_file_unparsable`: одна из версий не разбирается (ошибка не пропускается молча);
- `edit_unresolvable`: по вызову нельзя вычислить результат правки.

Новый тест, новый случай и уточнённый ассерт guard пропускает. Если имя определено дважды в Python,
действует последнее определение, поэтому затенить тест более слабым тоже нельзя. Guard не видит
замену ассерта более слабым при том же числе проверок, `skip`, `xfail` и ранний `return`: их проверяет
review. В Python список случаев guard находит и по имени, заданному в модуле или в теле класса, а
общий декоратор `both = pytest.mark.parametrize(…)` раскрывает. Нелитеральный список считается одним
случаем, а изменение списка последующим кодом, например `del CASES[1:]`, guard не видит. Файлы других
языков guard не сравнивает.
Сравнение отключает `quality_metrics.mutation.hardening.diff_guard: false`; по умолчанию оно включено
и при `mode: off`. Модуль сравнения guard загружает из
`.harness/health/isolated_runner_test_diff.py` (вместе с соседним `isolated_runner_csharp.py`), а без
него отказывает с `diff_guard_unavailable`.

**Мягкий отказ.** Hook печатает один JSON `PreToolUse` с `permissionDecision: deny` и причиной
`test-author: <причина>` и завершается кодом 0. Он не пишет файлов, не меняет dispatch и ledger и
не возвращает пользовательский ввод. Перед проверкой вызова guard заново проверяет активацию:
установлен ли agent с включённым hook, наследует ли он model и effort, корректны ли `test_paths`,
`test_runner` и зоны записи. Если эта проверка не прошла, отказ получает её причину или
`guard_unavailable`.

**Внутренний режим.** `test-author-guard.py --validate-config` печатает `{"status":"ok"}` или
`{"status":"disabled","reason":"<причина>"}`. Этот режим вызывает только
[`test-author-preflight.sh`](test-author-preflight.md).

## 3. Контракты

- **Вход:** JSON `PreToolUse` на stdin с `agent_type`, `tool_name`, `tool_input`. Корень проекта
  guard берёт из `CLAUDE_PROJECT_DIR`, а не из пути в вызове.
- **Причины отказа (закрытый набор):** `malformed_payload`, `write_outside_test_paths`,
  `write_path_invalid`, `patch_unparseable`, `runner_only`, `test_id_invalid`, `mutant_ref_invalid`, `tool_not_allowed`,
  `guard_unavailable`, `test_function_removed`, `assertion_removed`, `parameter_case_removed`,
  `test_file_unparsable`, `edit_unresolvable`, `diff_guard_unavailable`
  и причины проверки активации: `agent_missing`, `scoped_hook_unsupported`, `config_invalid`,
  `test_author_config_invalid`, `test_paths_missing`, `test_runner_missing`, `write_zone_rejected`.
- **Код выхода:** всегда `0`.

## Источник

[test-author-guard.py](https://github.com/PVMalove/agent-harness-next/blob/master/harness/project/hooks/test-author-guard.py),
[test_guard.py](https://github.com/PVMalove/agent-harness-next/blob/master/tests/test_author/test_guard.py),
[test_compatibility.py](https://github.com/PVMalove/agent-harness-next/blob/master/tests/test_author/test_compatibility.py),
[.harness/instructions/test-author.md](../agents/test-author.md)

## Смотрите также {#see-also}

- [Настройка test-author](../getting-started/settings/test-author.md): как включить тест-автора и задать тестовую зону.
- [Агент test-author](../agents/test-author.md): роль и границы субагента.
- [run-test](run-test.md): единственная команда, доступная субагенту.
- [test-author-preflight](test-author-preflight.md): проверка, что guard подключён.
- [/fast-implement](../guides/fast-implement.md): где субагент пишет тесты.
- [Мутационный QA](../guides/mutation-qa.md): настройки diff-guard и работа с мутантами.
