# Контекст для ролей

[Context Package](../../concepts/context.md) закрепляет для роли исходники, тесты и решения. Coordinator проверяет размер и свежесть пакета до отправки. Пакет подсказывает, что читать, но не заменяет проверку результата.

[Обзор оркестрации](../../backend-orchestration.md)

## Discovery Context и Context Package {#discovery-context-context-package}

Discovery Pipeline передаёт проверенный контекст от проектирования к dispatch. [`/grilling`](../../skills/grilling.md) ведёт
`Live Artifact` со списком кандидатных путей и добавляет путь только после явного согласия
пользователя. [`/to-spec`](../../skills/to-spec.md) сохраняет утверждённый список в эпике под
`## Relevant Files (Discovery Context)`. [`/to-tickets`](../../skills/to-tickets.md) назначает каждый путь подходящему
tracer-bullet тикету и строит Path inventory. Один вызов дешёвой модели (advisory) может добавить
только точные зависимости из этого Path inventory. Его ответ не считается ни evidence, ни authority.

Перед первым dispatch coordinator может зарегистрировать в ledger детерминированный Context Package:

```bash
python .harness/orchestration/coordinator.py --repo . context-package register \
  --batch <batch-id> --candidate-commit <candidate-sha> \
  --symbol-graph-depth 1 --min-starting-files 5 --max-starting-files 10 \
  --max-package-tokens 60000
```

Сборка пакета не вызывает LLM и работает по закреплённым (pinned) base и candidate commits.
Пакет содержит:

- точный diff;
- стартовые файлы с причинами, не больше `context_package_policy.max_starting_files`
  (по умолчанию 30);
- ограниченный граф символов и зависимостей;
- связанные тесты;
- краткие карточки ADR и прецедентов;
- SHA-256 и размер в байтах каждого файла;
- оценку токенов с запасом.

Структуру кода пакет берёт из [Repo Map](../../concepts/repo-map.md), а карточки решений — из
`docs/adr/` проекта. Если вы включили [память проекта](../../concepts/memory.md), пакет получает
из неё ещё и указатели на прошлые решения и уроки. Готовый пакет
batch агент может прочитать и сам: [MCP-сервер](../../concepts/mcp.md) отдаёт его инструментом
`context_package`, а карту проекта инструментом `repo_map`. Лимиты карты и пакета заданы в
[настройках верификации](../../getting-started/settings/orchestration/verification.md#context).

Побайтно одинаковые файлы (например, зеркало `.harness/instructions/*` ↔ `harness/project/instructions/*`)
остаются стартовыми файлами, но оценка учитывает их содержимое один раз. Причина второй копии
называет оригинал и требует держать копии одинаковыми.

Если оценка Markdown-файла не меньше `context_package_policy.section_index_min_tokens`
(по умолчанию 20000), файл входит в пакет как оглавление. `sections` перечисляет заголовки уровней
1–3 вне fenced code с `start_line` и `end_line`. Оценка учитывает только оглавление, а роль читает
лишь нужные ей диапазоны строк. Файл без заголовков учитывается целиком.

Python-файл при том же пороге входит как индекс символов: верхнеуровневые функции, классы и методы
классов. Вложенные в функции и методы определения индекс не перечисляет. Остальной код файла
покрывают указатели `module header` (до первого определения) и `module code` (между определениями,
после последнего и блоки вроде `if TYPE_CHECKING:`), поэтому индекс ничего не скрывает. Символы,
скрытые через `repo_map_policy.redact_symbols`, остаются в заголовках маркером `[REDACTED-SYMBOL]`.
Coordinator берёт индекс, только если он дешевле файла. Файл без определений, с синтаксической
ошибкой или в другом формате учитывается целиком.

Если пакет не помещается в лимит, coordinator по одному заменяет индексом самые тяжёлые стартовые
файлы, для которых индекс можно построить, пока пакет не уложится. Новый файл, который добавляет diff, так не
сократить: его текст уже лежит в diff. Связанные тесты и ADR остаются в пакете целиком.

Карточки прямых локальных зависимостей берут сигнатуры из Repo Map. Если сигнатур нет, пакет берёт
первые 30 строк файла. Этот контекст одного уровня не зависит от графа связей: глубину графа задаёт
`symbol_graph_depth`. Если пакет не помещается в token limit и после замены файлов индексами,
сборка завершается ошибкой и не обрезает пакет молча. Legacy-флаг `--max-package-size-bytes` можно
задать для дополнительной диагностики, но он не заменяет token limit.

С `schema_version` 5 вершина `symbol_graph` перечисляет ссылки низкой уверенности
(`ambiguous-name-ref`) в `ambiguous_references` и `ambiguous_referenced_by`; остальные ссылки имеют
вид `unique-name-ref`, а импорты — `import`. Ребро Cargo `manifest` (корневой `Cargo.toml` →
манифесты участников workspace, манифест пакета → `src/lib.rs`, `src/main.rs`, `[[bin]]`) пакет
учитывает как импорт. Карта задачи с seeds содержит только seeds и достижимые от них файлы, поэтому
недостижимый файл не занимает бюджет Repo Map. Поле `map_selection` записывает, какие разрешённые
политикой файлы не вошли в карту задачи и почему. Причины `budget` и `unreachable` называет сама
Repo Map в поле выдачи `omitted`: `budget` — путь от seeds есть, но файл не поместился в
`repo_map_policy.max_tokens`; `unreachable` — пути от seeds нет. `omitted` не входит в
`estimated_tokens` карты. Причину `no-path` пакет назначает сам: файл есть в Repo Map, но от
стартовых файлов до него нет пути в пределах `symbol_graph_depth`. Список содержит не больше 200
путей, а счётчики `budget_excluded`, `unreachable` и `no_path` точные. Файлы, которые исключает сама
политика, только считаются и не называются. Ещё поле хранит `symbol_graph_depth`,
`memory_max_tokens`, `repo_map_tokens` (`estimated_tokens` самой Repo Map) и `package_max_tokens`
сборки, поэтому консоль показывает две шкалы: Repo Map против `repo_map_policy.max_tokens` и
`symbol_graph` против бюджета пакета. `seed_paths` хранит seeds сборки в порядке брифа: сначала
файлы задачи, затем стандартные файлы. `context_package_policy.max_starting_files` (по умолчанию
30) — потолок, а не целевое число, и пути сверх него записываются в `seeds_truncated`. Набор
`seed_paths` входит в идентичность пакета: если принятый отчёт architect содержит `context_seeds`,
developer получает новый пакет на том же snapshot с seeds из литеральных
`commit_plan[].expected_paths` и `context_seeds.paths`. Пакет без `map_selection.reasons_version` записан до того, как
Repo Map стала называть причины: консоль показывает его счётчики `budget_excluded` и `unreachable`
как «—», а не как неверную причину. Пакет версии 4 читается, как раньше, а консоль показывает
уверенность его ссылок как `unknown`.

Запись пакета неизменяема, версионирована и проверяется по хэшу. Пакет общий для всего batch: на
одних base и candidate architect, developer и continuation sessions получают один ID пакета.
Новый пакет появляется только после нового candidate.

Coordinator не переиспользует пакет, если его зафиксированный источник из `memory.pointers` после
регистрации изменился, стал недоступен или отозван. Тогда следующий dispatch регистрирует новый пакет
с актуальными указателями. Старый пакет не меняется для уже выданных brief. Coordinator проверяет
свежесть пакета до handoff и не создаёт brief с устаревшим пакетом. Если и новый пакет устарел по
памяти, ошибка называет путь, ожидаемый и полученный `source_hash` и предлагает запустить
`harness memory rebuild .` из основного checkout или dispatch с `--no-memory`.

Brief передаёт краткую сводку: стартовые файлы, связанные тесты, прецеденты и закреплённые commits.
Полный diff хранится один раз, в пакете. Пакет не заменяет неизменяемый brief и не отменяет
обязательные self-report, heartbeat, review и QA.

## Смотрите также {#see-also}

- [Context Package и управление контекстом](../../concepts/context.md): зачем нужен пакет и как он экономит окно модели.
- [Repo Map](../../concepts/repo-map.md): как карта кода выбирает файлы и связи.
- [Память проекта](../../concepts/memory.md): какие решения и уроки попадают в указатели пакета.
- [MCP-сервер](../../concepts/mcp.md): как агент запрашивает контекст инструментом, а не из brief.
- [Верификация](../../getting-started/settings/orchestration/verification.md): поля `repo_map_policy` и `context_package_policy`.
- [CLI и конфигурация](../../reference/cli.md): команды `harness memory`, `repo-map` и бюджет контекста.
