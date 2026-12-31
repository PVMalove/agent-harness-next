# Фаза мутационного QA: реестр адаптеров, категориальная выборка, waivers и Release Gate

**Статус: ACCEPTED (2026-12-28).** Предложен 2026-12-25. Тикет #842, контракты — #1635,
развитие [ADR 0023](0023-incremental-verification.md) (инкрементальная проверка, `stage-evidence.v1` и Release Gate). Фиксирует архитектуру фазы
`mutation-qa`, контракт реестра адаптеров для Python и C#, расчёт метрик, обработку эквивалентных
мутантов и машинную проверку blocking-гейта в Rust.

## Контекст системы

Покрытие строк и прохождение тестов показывают, что код исполнялся, но не доказывают, что тесты
проверяют его поведение. Контракт [ADR 0023](0023-incremental-verification.md) обеспечивает
инкрементальный отбор тестов (`ChangeImpact`, `VerificationPlan`) и строгую проверку Release Gate
через `stage-evidence.v1` и Rust `qa.evidence.verify` (`native/harness-runtime/crates/state/src/qa_evidence.rs`),
но не измеряет способность тестов ловить регрессии. Ядро пакета `harness` не несёт внешних
runtime-зависимостей (ADR 0001), а clean-room QA исполняется офлайн в контейнерах и должен
работать как на Linux, так и на Windows (#1062).

## Действующий контракт

### 1. Самостоятельная фаза `mutation-qa` в LifecycleLedger и Release Gate

Мутационное тестирование выделяется в отдельную runner-owned read-only фазу конвейера
`qa → mutation-qa → publish` (при `mode: off` фаза пропускается):

- `mutation-qa` исполняется детерминированным runner-ом по аналогии с `qa`
  (`harness/orchestration/roles/qa.md`): роль не передаётся LLM-воркеру, а ручной `report submit`
  запрещён.
- Фаза получает отдельный immutable brief, собственный бюджет, лимиты таймаута, отдельный переход в
  `LifecycleLedger` (`operational_guards.py`, `transition_digest`, `required_gates`) и собственную
  запись в `runtime-store`.
- `mutation-qa` запускается только после принятого зелёного `qa` на том же `candidate_sha`, в
  изолированном clean-room checkout/контейнере; мутации никогда не попадают в candidate worktree,
  коммит или PR.
- **Исполнение (#1641):** фазу выполняет та же QA lane командой `qa run --dispatch <id>`: очередь,
  lease, откат сбоя и приём отчёта у неё общие с `qa`, а сам прогон живёт в
  `harness/orchestration/mutation_lane.py`. Движок работает в процессе coordinator на хосте, а тесты
  запускает интерпретатор проекта из одноразового checkout. Поэтому `batch create` с включённой
  политикой отклоняет `operations.mutation_qa.worker_image`, `resources` и контейнер
  `access_policy.operations.qa`: перенести код кандидата из контейнера на хост молча нельзя.
- **Выбор адаптера (#1640):** фаза берёт инструмент каждого языка из `tools` замороженной политики и
  создаёт адаптеры только тех языков, чьи production-файлы изменены (`select_adapter` в
  `harness/orchestration/mutation/registry.py`). Если таких файлов нет, фаза берёт встроенный
  `python-ast`: мутировать нечего, и внешний инструмент не нужен. Каждый файл получает адаптер своего языка, поэтому
  проект без C#-изменений не обязан иметь .NET. Если изменены файлы нескольких языков, адаптеры
  работают по очереди и делят один `stage_timeout_seconds`, а поля `tool`, `tool_version` и runtime
  отчёта соединяют значения языков через `+`.
- Адаптера `stryker-net` пока нет, его добавит #1691: до этого изменённые C#-файлы попадают в
  `scope.excluded` отчёта с причиной `unsupported-language`. Любое другое незарегистрированное имя
  инструмента даёт `tool-failure`, иначе `blocking` пропустил бы кандидата без единого мутанта.
- Публикация требует принятого `mutation-qa` на том же `candidate_sha`. Этот гейт держит
  coordinator; запись пары Release Gate в Rust он не меняет.
- **Flow (#1718):** гейт действует и для batch с flow (ADR 0057). `builtin-backend` при включённой
  политике получает этап `mutation-qa` между `qa` и `publish`, а flow проекта, который публикует
  ветку в обход этой фазы, `batch create` отклоняет сразу.

### 2. Плагинный реестр адаптеров `MutationAdapter` (Python и C#)

Ядро харнесса владеет планировщиком категориальной выборки, вычислением `mutant_fingerprint`,
дедупликацией, расчётом знаменателя и нормализацией в `mutation-report.v1` поверх единого
интерфейса `MutationAdapter`:

- **Python:** встроенный движок `python-ast` по умолчанию (stdlib `ast` + `coverage.py`
  `--cov-context=test` + `pytest`, нулевые внешние runtime-зависимости, кроссплатформенный Linux и
  Windows) плюс опциональные адаптеры внешних инструментов (`cosmic-ray`, `mutmut`) для проектов,
  которые уже держат их в своём образе/venv.
- **Внешние инструменты Python (#1640):** инструмент только перечисляет мутанты, а выборку, baseline,
  покрытие, таймауты, запуск тестов и отчёт harness выполняет тем же кодом, что и для `python-ast`.
  Запускать `cosmic-ray exec` или `mutmut run` целиком нельзя: `cosmic-ray` засчитывает таймаут как
  `KILLED` и не знает `no_coverage`, а `mutmut` работает в собственной копии проекта.
  - Адаптер запускает `external_driver.py` интерпретатором проекта и вызывает библиотечный API
    инструмента. API не объявлен публичным, поэтому версии ограничены: `cosmic-ray>=8.8,<9` и
    `mutmut>=3.8,<4`. Более ранний `cosmic-ray` падает на обработчике `except (OSError, module.Error)`,
    а `mutmut` до 3.8 не создаёт мутанты `IfExp`. Фаза ничего не скачивает: если пакета нет, версия вне диапазона или инструмент
    упал, прогон завершается с `tool-failure`, а не теряет мутанты молча.
  - В отчёт попадают только операторы четырёх категорий раздела 3; операторы литералов считаются
    `return-value` лишь внутри `return`. У `mutmut` нет операторов `error-handling`, и он не мутирует
    код вне функций и функции с декораторами, кроме `staticmethod` и `classmethod`. Поэтому
    инструменты дают одинаковый контракт отчёта, но разное число мутантов.
  - `mutmut` на Windows отклоняется уже при `batch create`: версии до 3.9.0 требуют `os.fork`, а более
    новые harness на Windows не проверял. Отказ предлагает `python-ast`, `cosmic-ray`, Linux или WSL.
- **C#:** адаптер `stryker-net` (`dotnet-stryker`), входящий сразу в первый объём поставки;
  исполняется офлайн в образе проекта с предустановленными .NET SDK, `dotnet-stryker` и локальным
  кэшем NuGet (с закреплением `image_digest`).
- Адаптер обязан записывать в отчёт `tool`, `tool_version`, версию runtime и `image_digest`.

### 3. Область, категории, знаменатель и лимиты

- **Область:** все точки ветвления целиком в каждом изменённом production-файле из
  `ImpactSet.changed` (тесты, фикстуры и конфиги исключаются). Агент не запускает собственные
  мутации мимо `MutationAdapter` и может предложить дополнительную проверку только как
  advisory-finding.
- **Категории и выборка:** четыре закрытые категории (`comparison-boundary`, `boolean-guard`,
  `return-value`, `error-handling`). При числе кандидатов выше `max_mutants` применяется
  детерминированный round-robin по категориям в порядке стабильного ключа
  `(category, file, line, col, operator_id)`. Отчёт фиксирует `available`, `selected` и `executed`
  по каждой категории.
- **Исходы и знаменатель:** закрытый словарь `mutation.outcome`: `killed`, `survived`,
  `no_coverage`, `timeout`, `error`, `equivalent`. Формула оценки:
  `score = killed / (killed + survived + no_coverage)`. Исходы `timeout`, `error`, `equivalent` и
  невыполненные мутанты публикуются отдельно и никогда не засчитываются как `killed`. Нулевой
  знаменатель записывается как `not_run` с причиной `no-mutants-in-scope` (не 100%) и пропускается
  Release Gate по аналогии с `no-tests-in-diff`.
- **Лимиты и неполный прогон:** значения по умолчанию `max_mutants = 60`,
  `per_mutant_timeout = max(5s, 3 * baseline_s)` с потолком `30s`, `stage_timeout_seconds = 300`,
  `min_score = 0.70` (проверяется в `blocking`). В `blocking`: `score < min_score` на полном прогоне
  даёт `fail` (маршрут `developer-retry`); `partial`, `stage_timeout` или сбой инструмента дают
  `blocked` (отказ Release Gate и решение координатора без списания developer-retry). В `advisory`
  `partial` не блокирует Release Gate и передаёт уже найденных `survived`.

### 4. Findings, `developer-retry`, waivers и защита от манипуляций

- **Стабильный fingerprint:** `mutant_fingerprint = sha256(path, symbol_or_branch, category, operator_id, normalized_diff)`
  в пределах версии файла; одинаковые мутанты дедуплицируются. Запись finding включает
  `mutant_fingerprint`, `file`, `line`, `col`, `symbol`, `category`, `operator_id`, `diff`,
  `outcome` (`survived` | `no_coverage`), `candidate_tests` и ссылку на `mutation-report.v1`.
- **Перенос в `developer-retry`:** в `system_fields.v1.json` добавляется `carried_item.source = "mutation-finding"`.
  При `blocking` `fail` findings автоматически уходят в `carried_items` для `developer-retry`; при
  `advisory` координатор или человек переносит их тем же каналом (`carry-over`). Разработчик
  закрывает каждый пункт через `carried_item_closure` (коммитом с тестом или `not_closed` с
  обоснованием эквивалентности для человека).
- **Подтверждённые эквивалентные мутанты (`.harness/mutation-waivers.json`):** Git-tracked файл,
  защищённый hook-ом от правки write-ролями (по образцу `protect-hook-policy`). Каждая запись
  содержит `mutant_fingerprint`, `symbol_body_sha256`, `rationale`, `approved_by` (человек) и
  `approved_at`. Исходный `survived` сохраняется в `mutation-report.v1`; при любом изменении тела
  функции waiver автоматически протухает.
- **Тройной барьер защиты:** политика мутаций замораживается при `batch create`; конфиг и
  `.harness/mutation-waivers.json` защищены hook-ом от write-ролей; после `developer-retry` новый
  кандидат заново проходит `qa` и `mutation-qa` с проверкой регрессии ранее убитых мутантов на
  неизменённом коде и проверкой удаления/ослабления тестов в `delta-review`.

### 5. Стабильность, кэширование, конфигурация и контракты Python/Rust

- **Baseline и сопоставимость:** перед первым мутантом `mutation-qa` выполняет контрольный
  baseline-прогон выбранных тестов в том же clean-room checkout (замер `baseline_ms`). Падение
  baseline немедленно завершает фазу с исходом `blocked` (`baseline-flaky`). Остальные исходы без
  оценки называет словарь `mutation.reason`: `preparation-failed` и `tool-failure` дают `blocked` в
  любом режиме, `partial` и `no-decided-mutants` — только при `blocking`, а при `advisory`
  завершают фазу с записью в `risks`; `no-mutants-in-scope` завершает фазу без оценки. Ни один из
  них не расходует `developer-retry`, а повторы на одном candidate ограничивает
  `operations.mutation_qa.max_infrastructure_retries`. Сравнение `score`
  до/после допустимо только при совпадении `comparison_fingerprint` (production-код, `tool`,
  `tool_version`, операторы, выборка и `environment_fingerprint`).
- **Кэш по fingerprint:** локальный кэш в `.harness/.sandboxes/cache/mutation/` (ключ включает код,
  тесты, `tool`/`tool_version`, политику, waivers, `environment_fingerprint`, `image_digest`)
  разрешён только для локальных diagnostic и `advisory`-прогонов. `blocking` `mutation-qa` для
  Release Gate всегда стартует холодным без кэша (сохраняет инвариант ADR 0023, раздел 4).
- **Конфигурация (полная настраиваемость всех параметров):** политика `quality_metrics.mutation`
  размещается в `.harness/project.json` (единый строгий контракт `harness/project/project.schema.json`
  и `validate_project_json` в `harness/health/project_files.py`) и замораживается при `batch create`.
  Все параметры настраиваются явно и имеют безопасные значения по умолчанию:
  - `mode`: `off` | `advisory` | `blocking` (по умолчанию `off`);
  - `tools`: выбор адаптера на язык (`python`: `python-ast` | `cosmic-ray` | `mutmut`,
    `csharp`: `stryker-net`); опциональные аргументы адаптера задаёт соседнее поле `tool_args` с
    теми же ключами языков (схема его принимает, но фаза аргументы пока не передаёт);
  - `categories`: список включённых категорий из 4 закрытых (по умолчанию все 4);
  - `sampling_strategy`: `category-round-robin` (по умолчанию);
  - `scope`: `changed-file`; опциональный список `exclude_paths` (glob-исключения сверх тестов и
    конфигов) — соседнее поле, а не часть `scope`;
  - `min_score` (по умолчанию `0.70`), `max_mutants` (`60`), `stage_timeout_seconds` (`300`),
    `per_mutant_timeout_min_seconds` (`5`), `per_mutant_timeout_multiplier` (`3.0`),
    `per_mutant_timeout_cap_seconds` (`30`);
  - `baseline_runs` (по умолчанию `1`), `local_cache_enabled` (по умолчанию `true` для
    diagnostic/`advisory`; в `blocking` игнорируется), `waivers_path` (по умолчанию
    `.harness/mutation-waivers.json`);
  - `hardening`: `{enabled, require_mutant_red, diff_guard, allow_new_test_on_no_coverage}` (все
    по умолчанию `true`).
  Контейнерные и runtime-параметры (`operations.mutation_qa`: образ `worker_image`, ресурсы,
  офлайн-доступ, кэши, таймаут lease и лимиты retry) размещаются в `.harness/orchestration.json` в
  отдельном объекте верхнего уровня `operations`, а не в `access_policy.operations`: тот описывает
  только доступ операций `qa`, `git` и `publish`. Поле `offline` принимает только `true`.
  Отдельный профиль POC не вводится: выключенный дефолт `off` безопасен, а для POC/демо
  документируется пример `advisory`.
- **Диагностика готовности в `harness health`:** отдельный модуль `harness/health/checks/mutation.py`
  (зарегистрированный в `harness/health/registry.py`) проверяет без сетевых вызовов и изменений
  машины: (a) валидность схемы `quality_metrics.mutation` и `.harness/mutation-waivers.json` (включая
  выявление протухших waivers); (b) наличие выбранных инструментов — Python + `pytest` + `coverage`
  для `python-ast`, бинарников и версий для `cosmic-ray`/`mutmut` (с предупреждением на Windows для
  `mutmut` v3), `dotnet` и `dotnet-stryker` в окружении или в настроенном образе
  `operations.mutation_qa` для `stryker-net`; (c) активность hook-защиты конфига и waivers.
  При `mode: off` health выводит статус «выключено» и готовый сниппет включения; при `advisory`
  нехватка инструмента даёт ⚠️ с точной командой настройки, при `blocking` — ❌ с пошаговой
  подсказкой настройки.
- **Контракты `stage-evidence.v1`, `systemFields.v1` и Rust:** `stage-evidence.v1` сохраняет
  обратную совместимость v1; добавляются `verification_plan.stage_kind = "mutation"`,
  `verification_plan.selection = "changed-files"` и опциональное поле стадии
  `mutation_report: FileRef` (ссылка на `mutation-report.v1` в `qa-artifacts/`). В
  `system_fields.v1.json` регистрируются роль и gate `mutation-qa`, `carried_item.source = "mutation-finding"`
  и словари `mutation.outcome`, `mutation.reason` и `mutation.hardening_mode`. Вид стадии `mutation` разрешён только в
  плане самой фазы: `verification_plan_policy` обычного QA его отклоняет. В Rust
  `qa_evidence.rs` запись пары Release Gate расширяется до contract v3 (с обратной совместимостью v1/v2) полем `mutation_gate: off|advisory|blocking`: при
  `blocking` `qa.evidence.verify` требует принятый `mutation-qa` на том же `candidate_sha` с
  валидным `stage-evidence.v1` (`pass` или `not_run` с `no-mutants-in-scope`) и полным
  `mutation-report.v1` (`completeness == "complete"`).

### 6. Режим `mutation-hardening` в `tdd` и тест-авторе

При закрытии `carried_items` вида `mutation-finding` скилл `tdd` (`skills/first-party/engineering/tdd/`)
и опциональный субагент `test-author` (`harness/project/agents/test-author.md`,
`harness/orchestration/roles/references/developer-test-author.md`) переключаются в явный режим
`mutation-hardening`:

- **Явный `hardening_mode`:** запись `mutation-finding` в `carried_items` задаёт
  `hardening_mode`: `strengthen-existing` для `survived` с непустым `candidate_tests` (приоритетно
  усиливается существующий тест — уточнение ассерта, добавление граничного случая в
  `@pytest.mark.parametrize` / `[Theory]` — без создания дублирующих тестов, при сохранении
  принципа «один тест — одно поведение») или `add-missing` для `no_coverage` (либо если
  `candidate_tests` относится к другому поведению — с явным `contract_gap`/обоснованием).
- **Изолированное Red-доказательство (`--mutant-ref`):** в защищённом раннере
  `harness/project/hooks/run-test.sh` и `harness/project/hooks/test-author-guard.py` добавляется
  флаг `--mutant-ref <finding_ref>`. Раннер во временной clean-room копии (без доступа `test-author`
  к production-коду и без правки candidate worktree) проверяет оба условия: усиленный тест падает
  на целевом мутанте (`red-on-mutant`) и проходит на текущем кандидате (`green-on-candidate`),
  возвращая статус `killed_mutant` (или `mutant_survived` при провале усиления) вместо отказа
  «уже зелёный». Форма вызова одна: `run-test.sh <test-id> --mutant-ref <finding_ref>`.
  - **Формат `finding_ref`:** `<file>:<mutant_fingerprint>`, оба поля дословно из записи `mutants[]`
    отчёта `mutation-report.v1`. Ссылку строит `finding_ref(file, fingerprint)` из
    `harness/health/isolated_runner_mutant.py`; она возвращает `None`, если путь не выражается в
    формате (пробел, скобки, не-ASCII), и тогда finding не несёт `finding_ref`. Потребитель, который
    создаёт `carried_items` (#1644), записывает результат этой функции в поле `finding_ref`.
  - **Ровно один мутант:** одинаковые выражения одного символа имеют общий fingerprint, поэтому
    раннер берёт первого по `stable_key` — того же представителя, которого оставляет `plan_mutants`.
  - **Ответы:**

    | Кандидат | Мутант | `result` | `reason` | Код выхода |
    | --- | --- | --- | --- | --- |
    | прошёл | код 1 | `killed_mutant` | `red_on_mutant` | 0 |
    | прошёл | прошёл | `mutant_survived` | `green_on_mutant` | 1 |
    | упал | не запускался | `candidate_failed` | `test_failed` | 1 |
    | таймаут | не запускался | `candidate_failed` | `timeout` | 1 |
    | прошёл | таймаут | `mutant_timeout` | `timeout` | 1 |
    | прошёл | другой код | `mutant_error` | `test_failed` | 1 |
    | отказ в любой фазе | — | `refused` | причина | 3 |

    Ссылка добавляет причины отказа `mutant_ref_invalid`, `language_not_supported`,
    `mutant_not_found` и `mutation_unavailable`.
  - **Временная копия:** копируются изменённый файл и тестовые зоны, а не весь checkout. Файл
    монтируется только на чтение поверх исходного внутри mount namespace (ADR 0035). Полная копия
    checkout отклонена: editable-установки и абсолютные пути вели бы из неё в код без мутанта и давали
    бы ложный `mutant_survived`.
  - **Язык:** его выбирает расширение файла. Сейчас поддержан только `.py`; C# и другие языки получают
    `language_not_supported`, поддержку C# добавляет #1690.
  - **Launcher-ы:** `test_author.py run --mutant-ref` и адаптеры Codex, Gemini и Antigravity передают
    ссылку раннеру дословно. Эти адаптеры отклоняют недопустимую ссылку до вызова модели, а для runtime
    `claude` её проверяет раннер, когда автор его вызывает.
- **Структурный diff-guard:** `test-author-guard.py` и защищённый раннер выполняют структурную
  проверку diff теста (AST-анализ для Python и структурный/синтаксический анализ для C#) и
  блокируют удаление существующих тестовых функций, ассертов или параметров параметризации.
  Для Python проверку выполняет `harness/health/isolated_runner_test_diff.py`, для C# её добавляет
  #1690. База сравнения — файл на диске, а не `HEAD`, поэтому незакоммиченные тесты тоже защищены, а
  обойти проверку в два шага нельзя. Сравнивается число проверок в функции: замену ассерта более
  слабым, `skip`, `xfail`, ранний `return` и изменение списка случаев последующим кодом
  (`del CASES[1:]`) ловит `delta-review`. Проверка включена и при `mode: off`; её отключает только
  `hardening.diff_guard: false`.
  Launcher-ы Codex, Gemini и Antigravity выполняют её при каждом запуске, в том числе без
  `--mutant-ref`: ослабляющее предложение получает `test_weakened`. Это единственное намеренное отличие
  запуска без ссылки от прежнего поведения; hook-а у этих адаптеров нет, поэтому иначе обычный запуск
  остался бы без защиты.
  Законный рефакторинг теста остаётся доступен только через `developer` с обязательной проверкой
  в `delta-review`.

## Отклонённые варианты

- **Стадия `kind="mutation"` внутри обычного QA dispatch.** Смешивает бюджеты и таймауты
  функционального QA с мутационным прогоном и не позволяет перезапускать мутационный анализ
  отдельно от полного QA.
- **Post-QA advisory-прогон вне `stage-evidence.v1` и Rust Release Gate.** Не обеспечивает машинной
  проверки `blocking`-гейта в `qa.evidence.verify` и нарушает требование единого authority.
- **Только внешние инструменты без встроенного Python-движка.** Нарушает принцип нулевых
  runtime-зависимостей (ADR 0001), усложняет офлайн clean-room на Windows (`mutmut` до 3.9.0 опирается на
  `os.fork`) и требует дополнительной обвязки для `no_coverage` и категориальной выборки.
- **Хранение waivers только в локальном `runtime-store` или в in-code pragma.** Локальный ledger не
  виден в CI и другим разработчикам; pragma засоряет production-код и повышает риск обхода агентом.
- **Подъём версии до `stage-evidence.v2`.** Ломает обратную совместимость существующих читателей и
  раздувает схему стадий деталями мутационного анализа.
- **Текстовое правило `mutation-hardening` без `--mutant-ref` и без diff-guard.** Оставляет
  `test-author` без мгновенного Red-доказательства против мутанта (проверка откладывается до
  повторного `qa → mutation-qa`) и не предотвращает машинно ослабление существующих проверок.

## Операционные последствия

- Требуется синхронное обновление Python-ядра (`LifecycleLedger`, `operational_guards`,
  `carried_items`, `project.schema.json`, `validate_project_json`, `orchestration.schema.json`,
  `stage_evidence.py`, `system_fields.v1.json`) и Rust-workspace (`contracts`, `state/qa_evidence.rs`,
  golden fixtures и тесты drift).
- Хуки защиты политик должны блокировать запись write-ролей в блок `quality_metrics.mutation` файла
  `.harness/project.json` и в `.harness/mutation-waivers.json`.
- При смене `tool` (например, с `python-ast` на `cosmic-ray`) `comparison_fingerprint` меняется, и
  сырые проценты разных движков не сравниваются как улучшение или регрессия.
- Проекты с `mode: off` (или без блока `quality_metrics.mutation`) не получают новых стадий,
  дополнительных approval и накладных расходов.
- Защищённый контур `test-author` (`run-test.sh` и `test-author-guard.py`, ADR 0035) получает
  поддержку `--mutant-ref` и структурного diff-guard для Python и C#, сохраняя запрет на запись
  `test-author` в production-код.
- Сервер консоли (`harness/console/kernel/`, `harness/console/backend/`) и Веб-консоль
  (`harness/console/frontend/`) получают поддержку всех параметров `quality_metrics.mutation` и
  `operations.mutation_qa`, управление `.harness/mutation-waivers.json` с подтверждением человека,
  отображение фазы `mutation-qa`, `mutation-finding` в `carried_items`, диагностики `harness health`
  и просмотр `mutation-report.v1` (RU/EN, проверки `web-typecheck`, `web-build`, `web-test`, e2e).
