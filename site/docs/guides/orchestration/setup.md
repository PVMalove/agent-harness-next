# Включение и конфигурация

Включите capability, проверьте конфигурацию и оцените границы задачи до создания batch. Все поля описаны в разделе [Настройки](../../getting-started/settings/orchestration/index.md).

[Обзор оркестрации](../../backend-orchestration.md)

## Включение {#1}

Для нового git-репозитория выберите только `backend-orchestration`. CLI сам добавит зависимость
`engineering-suite`.

```bash
python3 harness/bin/harness.py init /path/to/repository \
  --project-type software \
  --stack python \
  --capability backend-orchestration \
  --base-branch main \
  --language ru \
  --qa-gate-command "python -m pytest"
```

В PowerShell замените `python3` на `python`, а `\` на обратную кавычку. Не передавайте
`engineering-suite` отдельно: capability уже включает её через `extends`.

Если харнесс в проекте уже установлен, сначала посмотрите локальный drift, затем обновите набор
capability:

```bash
python3 harness/bin/harness.py diff /path/to/repository
python3 harness/bin/harness.py update /path/to/repository --capability backend-orchestration
```

`--capability` задаёт весь состав, поэтому повторите флаг для стандартов, если они установлены. Если
управляемые файлы изменены локально, `update` остановится. Флаги перезаписи описаны в
[руководстве по обновлению](../update.md#update). После каждого включения или изменения конфигурации
выполните:

```bash
python3 harness/bin/harness.py health /path/to/repository
```

## Runtime {#runtime}

Раздел нужен, если установлена `backend-orchestration`. Состояние оркестрации хранит runtime
store, и записывает в него только процесс `harness-runtime serve`. Новый проект получает store
одной командой. Её выполняет человек и сам указывает approval:

```bash {.ah-code-wrap}
harness-runtime init --repo /path/to/repository \
  --approved-by <человек> --approved-at <время RFC 3339> --reason <текст>
```

Проекту с ledger установки 1.x нужна однократная миграция `harness-runtime migrate`, тоже с
одобрения человека. Порядок описан в [руководстве по миграции на 2.0](../upgrade-2-0.md).

После `init` или миграции `serve` должен работать всё время, пока вы пользуетесь оркестрацией.
Запускайте его вне песочницы агента, а останавливайте командой `harness-runtime stop`:

```bash {.ah-code-wrap}
harness-runtime serve --repo /path/to/repository
python3 .harness/orchestration/coordinator.py --repo . runtime status
```

`runtime status` печатает pid, версию и протокол запущенного runtime. `harness-runtime restart`
останавливает процесс и сразу запускает новый: он нужен после правки секции
[`logging`](../../getting-started/settings/orchestration/policies.md#logging) и переменных окружения,
которые `serve` читает при запуске. Правка `approval_policy` перезапуска не требует. Остановка runtime
не завершает запущенных worker, но обрывает запуск [Autopilot](decisions.md#autopilot).

Если runtime не запущен, отказывают:

- `coordinator.py` команды `batch`, `dispatch`, `qa` и `recovery`: код 2 и `[runtime_unavailable]`;
- `harness cleanup`: worktree остаются с причиной «runtime does not answer»;
- `harness worktree-remove`: та же причина отказа.

Состояние runtime показывают `harness health` (проверка `orchestration.runtime` со строкой «Как
исправить») и [веб-консоль](../../demo/index.md): индикатор «Runtime» в
заголовке и команда запуска на страницах оркестрации. В Claude Code runtime запускает hook
[автозапуска](operations.md#runtime-autostart). В Codex и на Windows запускайте процесс сами: в
отдельном терминале или как пользовательский сервис. Пример для `systemd --user`:

```ini {.ah-code-wrap}
# ~/.config/systemd/user/harness-runtime.service
[Unit]
Description=harness-runtime serve

[Service]
ExecStart=/abs/path/to/harness-runtime serve --repo /path/to/repository
Environment=PATH=/usr/local/bin:/usr/bin:/bin
Restart=on-failure

[Install]
WantedBy=default.target
```

```bash {.ah-code-wrap}
systemctl --user daemon-reload
systemctl --user enable --now harness-runtime.service
```

Сервис получает своё окружение, а не окружение вашего shell:

- **`PATH`.** В `ExecStart` укажите абсолютный путь к `harness-runtime`. Для контейнерного
  исполнителя добавьте в `Environment=PATH=` каталог `docker` или `podman`.
- **`XDG_RUNTIME_DIR`.** systemd задаёт сервису `/run/user/<uid>`. Клиенты ищут сокет в том же
  каталоге, поэтому в shell, где работают агент и coordinator, задайте то же значение. Если
  в shell переменной нет, клиент ищет сокет в `/tmp/harness-<uid>` и не находит runtime.

## Настройка `.harness/orchestration.json` {#2-harnessorchestrationjson}

Назначения ролей, команды проверок и политики выбирайте по [справочнику полей](../../getting-started/settings/orchestration/index.md). Если seed-конфига нет или он пуст, coordinator берёт дефолты для `in-process`. Заданные политики coordinator объединяет с дефолтами, даже если `assignment_plans` нет. Проверьте конфигурацию до dispatch.

### Нормализация и проверка конфига {#_3}

При загрузке coordinator нормализует конфиг только в памяти (`normalization.v1`). Для перечисленных
enum-полей он убирает пробелы по краям, приводит регистр и применяет документированные алиасы
(`in_process` → `in-process`, `manual-all` → `manual_all`, `low-risk` → `low_risk`,
`auto-pilot` → `auto_pilot`). На каждое
исправление он выдаёт предупреждение (WARN) с ID поля, а файл не меняет. ID, модели, пути и команды
он не нормализует. Битый JSON, дубликат ключа, секрет и неоднозначное значение дают ошибку. При
дубликате ключа coordinator никогда не берёт последнее значение.

- `config validate --json` печатает диагностику: файл, JSON pointer, код, допустимые значения и
  безопасную копию полученного значения. Если конфиг невалиден, команда завершается с кодом 2.
- `config validate --canonical --json` вдобавок отклоняет написание, которое требует
  нормализации (код `config-noncanonical`).
- `config validate --fix --dry-run --json` показывает diff безопасной нормализации.
  `config validate --fix --json` записывает его одной транзакцией и сохраняет резервную копию.

### Бюджет контекста и preflight {#preflight}

Coordinator не создаёт batch, пока `batch preflight` не подтвердит ограниченный scope. `batch create`
вызывает preflight сам. Укажите ожидаемые changed paths, один bounded context или сервис и
размер diff с запасом. Если значения превышают политику проекта, сначала разделите задачу через
[`/to-tickets`](../../skills/to-tickets.md). Не отдавайте её architect как задачу на исследование:

```bash
python .harness/orchestration/coordinator.py --repo . batch preflight \
  --ticket '#123' --allowed-path 'services/payments/**' \
  --definition-of-done 'Добавить валидацию платежа' \
  --expected-file services/payments/validation.py \
  --expected-service payments --expected-changed-lines 120
```

Без `preflight_policy` coordinator ограничивает пункты DoD (5), dependencies (3), файлы (12),
сервисы (1), diff (800 строк) и ожидаемый контекст (80k tokens). Пример `orchestration.example.json`
задаёт 8/5/25/2/2000/150k. Проект меняет эти значения в `preflight_policy`.

С `--allowed-path` ответ `batch preflight` содержит `scope_hints`: отслеживаемые Git тесты под
`tests/`, которые импортируют Python-модуль из `--expected-file` и лежат вне `allowed_paths`.
Именно такими тестами batch чаще всего приходится расширять после планирования, поэтому добавьте
нужные из них в `--allowed-path` до `batch create`. Подсказка только рекомендательная: если запрос к
Git не удался, список пуст. Как расширить scope уже созданного batch, описано в разделе
[«Расширение scope batch»](decisions.md#scope-extension).

`context_package_policy` оценивает токены с запасом и резервирует место для системных инструкций.
Байтовый предел остался только для диагностики и совместимости. `symbol_graph_depth` (по умолчанию 2)
задаёт глубину import-графа для *каждого* автоматического [Context Package](context.md). Это касается и пакетов,
которые coordinator строит сам при `dispatch create` для architect, developer и code-review, а не
только ручного `context-package register`.

`--max-package-tokens` в `context-package register` только ужесточает потолок для одного пакета.
Значение выше `context_package_policy.max_tokens` из конфига coordinator отклоняет с ошибкой и не
применяет молча. Поднять лимит можно только в `context_package_policy.max_tokens` конфига проекта.
После правки `harness health` должен пройти.

`max_related_tests` (по умолчанию 25) работает как отдельный предохранитель с явной ошибкой. Если
import-граф стартовых файлов задевает больше связанных тестов, сборка пакета завершается ошибкой и
не добавляет молча половину тестов в оценку токенов.
`--max-related-tests` меняет этот предел для одного ручного `context-package register`.

Все role sessions на одних base/candidate используют один неизменяемый общий Context Package.
Новый пакет coordinator строит только для нового candidate. `continuation_policy` (2 continuations,
из них не больше одного автоматического resume после 429) и `retry_policy` (один developer retry)
ограничивают число циклов. `harness health` проверяет все поля. Для effort допустимы только
документированные уровни (`none`…`ultra`).

### Tool policy и context budget в brief {#tool-policy-context-budget-brief}

Кроме model, effort и `verification_commands`, каждый неизменяемый brief записывает ещё два значения.
Coordinator берёт их из `.harness/orchestration.json`, а не из чата:

- `allowed_tools`: рабочий набор инструментов этой роли. Без `tool_policy` действует дефолт
  режима из manifest. Режим `read-only` (architect, code-review, qa) получает `Read`, `Grep`, `Glob`,
  `Bash` без `Edit` и `Write`. Режим `write` получает те же инструменты плюс `Edit` и `Write`.
  Read-only роль работает по Context Package, не сканирует весь репозиторий и не загружает лишние
  инструменты. Это рабочий набор роли, а не deny-list: brief не отключает глобальные инструменты
  runtime.
- `context_budget`: число токенов из `adaptive_continuation_policy.context_limit` (по умолчанию
  150000). От этого же порога считается `context_advisory`. `dispatch create` (и с `--propose`)
  отклоняет автоматический Context Package, если его `estimated_tokens` больше бюджета, даже когда
  оценка укладывается в `context_package_policy.max_tokens`. Потолок пакета может быть выше бюджета
  роли, но роль должна получить пакет, который помещается в её контекст.

Проект переопределяет набор необязательным полем `tool_policy`. Запись роли важнее записи режима,
а запись режима важнее встроенного дефолта:

```json
"tool_policy": {
  "modes": {"read-only": ["Read", "Grep", "Glob"]},
  "roles": {"qa": ["Read", "Grep", "Glob", "Bash"]}
}
```

`harness health` принимает только ключи `modes` (`read-only` или `write`) и `roles` (имена из role
manifests). Значение должно быть непустым списком уникальных строк. Brief без этих двух полей
(созданный до их появления) остаётся валидным. Brief только с одним из полей или с неверной формой
значений coordinator отклоняет. Brief фиксирует выбор на момент approval и потом не меняется.
Поэтому поздняя правка `tool_policy` или `context_limit` не делает созданный dispatch невалидным.
Новые значения попадут только в следующие brief.

### Политика операционных циклов: attention, approval TTL и extensions {#attention-approval-ttl-extensions}

Три необязательных раздела `.harness/orchestration.json` задают, как coordinator останавливает
зациклившиеся retry и проверяет approval. Пропущенное поле получает дефолт. Итоговые значения
coordinator записывает в каждый brief как `orchestration_policy`. Поэтому правка файла во время
dispatch не меняет условия, под которыми его утвердили:

```json
"attention_policy": {"retry_queue_seconds": 3600, "max_infrastructure_retries": 2, "stale_dispatch_seconds": 3600},
"approval_ttl_seconds": 3600,
"extensions": {"transport_health": "none", "verification_environment_health": "none",
               "retry_reason_classifier": "none", "context_telemetry_provider": "none", "human_notifier": "none",
               "runtime_access": "none"}
```

- `attention_policy`: пороги флага `needs_attention` (см. [Attention state](decisions.md#attention-state)).
  Поля задают, сколько принятый retry может ждать своего dispatch, сколько operational retry
  (`verification-infrastructure`, `transport`, `context-pressure`) допустимо на один candidate
  (`0` запрещает их совсем) и после какого молчания живой dispatch считается stale.
  `heartbeat_interval_seconds` (по умолчанию 300) задаёт, как часто worker шлёт heartbeat. Brief
  записывает интервал не больше трети `stale_dispatch_seconds`.
- `approval_ttl_seconds`: срок жизни явного `--approved-at`. Более старое approval или approval с
  датой в будущем coordinator отклоняет и повторно не использует. Если поля нет, approval не
  истекает. Пример `orchestration.example.json` задаёт `14400`, и `harness init` создаёт конфиг
  из этого примера.
- `extensions`: подключаемые интерфейсы вне ядра coordinator: `transport_health`,
  `verification_environment_health`, `retry_reason_classifier`, `context_telemetry_provider`,
  `human_notifier`, `runtime_access`. Значение может быть `none` (дефолт, ничего не делает), именем,
  которое зарегистрировал хост-процесс, или `module:factory` (фабрика без аргументов в импортируемом
  модуле). Неизвестное имя даёт отказ (fail-closed). Ни один extension не добавляет model tool и не
  меняет system prompt.

`harness health` проверяет форму всех трёх разделов.

## Смотрите также {#see-also}

- [orchestration.json](../../getting-started/settings/orchestration/index.md): все поля конфигурации с типами и значениями по умолчанию.
- [План доступа worker](access.md): сеть, файлы и контейнер для ролей до первого запуска.
- [Запуск и отчёты](run.md): создание batch, отправка dispatch и приём отчёта.
- [Миграция с 1.x на 2.0](../upgrade-2-0.md): перенос прежнего ledger в runtime store.
- [Контейнер](../../getting-started/settings/container.md): подготовка Docker или Podman для исполнителя.
- [Troubleshooting](../troubleshooting.md): что делать, если runtime или проверка конфигурации отказывает.
