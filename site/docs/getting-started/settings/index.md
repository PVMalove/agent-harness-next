# Настройки проекта

Проект настраивают два основных контракта в `.harness/` и несколько файлов рядом с ними.
`project.json` описывает сам проект: язык, ветки, команды QA gate, трекер, тестовую зону, hook
policy и память. `orchestration.json` описывает, как coordinator и runtime ведут роли, согласование,
доступ и проверки. Он появляется вместе с capability `backend-orchestration`. Кроме них, настройку
дополняют инвентарь интеграций, сгенерированная hook policy, native-конфиги рантаймов, секреты и
окружение.

## С чего начать настройку {#agent-setup}

??? quote ah-skill-text "Промпт для агента: с чего начать"

    ```text
    Help me choose where to begin configuring this installed harness.

    Follow repository instructions. Keep questions, choices and user-facing summaries in Russian.
    Read existing configuration and installed documentation before proposing changes; missing files
    are not permission to initialize or overwrite anything. Ask only for unresolved facts, one question
    at a time. Offer 2-4 concrete choices plus «Другое», with one consequence each. Put an evidence-based
    recommendation first and mark it «Рекомендуется»; otherwise ask for the missing fact.
    Never read authentication files or request, print, copy or store token/key values.

    Read .harness/project.json, orchestration.json, integrations.json and harness.lock only if present,
    plus installed schemas/examples and settings documentation. Inspect available health diagnostics.
    Explain which settings are already valid, missing or blocked. Ask what the user wants to achieve:
    basic project workflow, role orchestration, external/container execution or integration inventory.
    Start with project metadata, branches and actual QA commands. Add orchestration only when required
    and installed; ask about providers, models and transports instead of selecting them silently.
    Keep approval, access, verification, context and environment decisions separate. Use the relevant
    page's focused prompt for the next group. Ask about environment-variable names only; credentials
    are entered by the user privately. Agree on one small configuration step before editing.

    Preserve unrelated configuration. Show the exact proposed diff, assumptions and remaining
    prerequisites. Wait for approval, then apply only the approved diff with Edit/Write.
    Run harness health and, when orchestration is installed, config validate --canonical --json.
    Distinguish skipped from passed checks.
    Report results and the next smallest step. Do not install tools, change credentials/trust,
    start or restart services, migrate state, send workers, change Git, commit or open a PR.
    Give any such commands for separate review instead of executing them automatically.
    ```

## Два основных контракта

Оба файла находятся в `.harness/`.

| Контракт | Кто создаёт, кто читает, чем проверяется |
| --- | --- |
| [project.json](project.md) | Установщик создаёт его из шаблона при `harness init`, `adopt` или `update`, если файла ещё нет. Дальше файл ведёт проект. Читают qa-gate, pr-composer, code-review, to-guide, test-author и hooks. Health: `files.project_json`. |
| [orchestration.json](orchestration/index.md) | Появляется с capability `backend-orchestration`: если файла нет, установщик копирует его из `.harness/orchestration.example.json`. Дальше файл ведёт проект. Читают coordinator, `harness-runtime` и мастер настройки консоли. Health: `files.orchestration_config`. |

Установщик создаёт `project.json` один раз и больше его не перезаписывает. `orchestration.json`
он тоже создаёт, только если файла нет. `harness update` обновляет управляемый пример
`.harness/orchestration.example.json`. Проектный `orchestration.json` он заменяет новой версией,
только если вы файл не меняли: содержимое совпадает с baseline, записанным в `harness.lock`.
Изменённый файл перезаписывают только явные флаги `--force-seed-file .harness/orchestration.json`,
`--force-seed-files` или `--force`.

## Что ещё входит в настройку

Кроме двух контрактов, у проекта есть настройки, которые задаются отдельно:

- [`.harness/integrations.json`](integrations.md): инвентарь native-конфигов. В нём пути, sha256, runtime'ы,
  `secret_refs` и действие `verify`. Файл проверяет `files.integrations`.
- [`.harness/skill-profiles.json`](skill-profiles.md): необязательные профили скиллов для main checkout и внешних
  worker-ов и бюджет стартового контекста. Профили собирает `harness update`, проверяют
  `files.skill_profiles` и `files.context_budget`.
- `.harness/flows.json`: необязательный каталог ресурсов, именованные профили и графы flow с
  версией `1`. Без файла действует встроенный pipeline. Harness файл не создаёт, и `harness update`
  его не перезаписывает. Файл проверяют `files.flows` и команда `harness flows`. Подробности — в
  разделе [«Flow проекта»](#flows) ниже.
- `.harness/hook-policy.json`: его генерирует установщик, вручную файл не правят. Дрейф показывает
  `hooks.policy`, исправляет `harness update`. Формат и проверка описаны в
  [установке hooks](../../hooks/install-and-update.md).
- `.harness/standards.json`: языки, технологии и масштаб проекта для
  [библиотеки стандартов](../../guides/standards-library.md). Файл необязательный: его
  создаёте вы, а установщик кладёт рядом только схему. Проверяет его `standards.config`.
- Native-конфиги: `.mcp.json`, `.claude/settings.json`, `.kimi/mcp.json`, `opencode.json`, `opencode.jsonc` и
  настройки hooks каждого AI-клиента, например `.claude/settings.local.json`, `.codex/hooks.json` и
  `.gemini/settings.json`. Их читает свой runtime. Harness
  учитывает их в инвентаре. При установке hooks он добавляет управляемые записи и сохраняет
  остальные настройки. Заменить файл целиком можно только отдельным явным действием.
- [Секреты](secrets.md): `secret_refs` и `access_policy.*.environment` содержат только имена. Значения хранят
  авторизация CLI, окружение или native-конфиг интеграции. Контейнер получает их из окружения
  `harness-runtime serve`. Токены IPC и консоли создаются отдельно.
- [Зависимости](environment.md): Python 3.12 или новее, `uv` и Git. Backend-оркестрации нужен `harness-runtime`
  (для сборки нужен Rust 1.100.1 или новее), контейнеру нужен Docker или Podman. Проверки окружения
  имеют префикс `environment.*`. Зависимости вашего проекта harness не устанавливает.

## Flow проекта {#flows}

`.harness/flows.json` описывает, через какие стадии проходит задача. Coordinator исполняет граф: при
создании batch он закрепляет выбранный flow и ведёт задачу по его стадиям. Здесь перечислены правила
полей. Устройство flow объясняет [обзор](../../guides/custom-flows.md), а собрать свой pipeline по шагам помогает
руководство [«Свои скиллы и pipeline»](../../guides/flow/build.md).

```json
{
  "$schema": "./flows.schema.json",
  "version": 1,
  "default_flow": "standard",
  "resources": {
    "tdd": {"kind": "skill", "source": {"type": "local", "path": ".harness/skills/tdd"}}
  },
  "profiles": {"backend": {"resources": ["tdd"]}},
  "flows": {
    "standard": {
      "start": "developer",
      "stages": {
        "developer": {"kind": "role", "role": "developer", "profile": "backend", "max_visits": 3, "on": {"completed": "review"}},
        "review": {"kind": "role", "role": "code-review", "max_visits": 3, "on": {"completed": "approve", "changes_requested": "developer"}},
        "approve": {"kind": "gate", "gate": "human-approval", "on": {"approved": "end", "rejected": "halt"}}
      }
    }
  }
}
```

- `version` обязателен и равен `1`; другое значение валидатор отклоняет.
- `resources` — каталог ресурсов: `kind` — `skill`, `rule` или `agent`, `source` — один из трёх
  видов:
  - `{"type": "local", "path": ...}` — путь внутри проекта. Путь остаётся внутри проекта и после
    разрешения символических ссылок, иначе профиль не применяется.
  - `{"type": "installed", "name": ...}` — установленный ресурс main checkout:
    `.harness/skills/<name>/`, `.claude/rules/<name>.md` или `.claude/agents/<name>.md`.
  - `{"type": "git", "url": ..., "commit": ..., "path": ...}` — ресурс из Git-репозитория,
    закреплённый полным commit ID из 40 или 64 шестнадцатеричных символов в нижнем регистре.
    Ветка, тег и сокращённый ID не принимаются. `path` — путь ресурса внутри репозитория без `..`.
    `url` принимает только `https://`, `ssh://`, `file://` и форму `user@host:path`; логин, пароль
    или токен в URL, а также query и fragment валидатор отклоняет. Авторизацию выполняет
    настроенный credential helper Git, поэтому секреты не попадают в `flows.json`. Git submodules и
    Git LFS не поддерживаются.
- `profiles` — именованные наборы ресурсов; каждый id должен быть в `resources`, повторы
  запрещены. Пустой массив `"resources": []` задаёт явно пустой профиль: его применение к worktree
  не показывает агенту ни одного ресурса и не возвращает полный набор.
- `flows` — графы. У flow есть стадия `start` и `stages`, не больше 64. Стадия `role` называет
  установленную роль из `.harness/orchestration/roles/` или роль проекта из `.harness/roles/` и, по
  желанию, профиль. Необязательное `purpose` равно `work` (по умолчанию) или `publish`: стадия
  публикации ветки. Стадия `gate` поддерживает `human-approval` и `review-gate`.
- `on` связывает исход стадии с целью. Исходы роли: `completed`, `changes_requested`, `blocked`,
  `failed`; исходы `human-approval`: `approved`, `rejected`; исходы `review-gate`: `approved`,
  `changes_requested`, `changes_requested_unslop`, `blocked`. Цель — стадия того же flow, `end` или
  `halt`. Переход для `completed` или `approved` обязателен. Без перехода `blocked` flow ждёт решения
  человека, любой другой исход без перехода останавливает flow.
- Стадия на цикле обязана иметь `max_visits` от 1 до 100, поэтому любой цикл конечен. Стадии вне цикла
  `max_visits` нужен только для возврата к ней командой `batch rewind`. Стадия, недостижимая от `start`,
  считается ошибкой.
- `default_flow` обязателен и называет flow из `flows` или встроенный `builtin-backend`. Явный выбор
  flow из файла важнее `default_flow`, но файл всё равно проверяется целиком: отсутствующий или
  неизвестный `default_flow` даёт ошибку до запуска. Явный `--flow builtin-backend` файл не читает.
- Имя `builtin-backend` зарезервировано: описать в `flows` свой flow с таким именем нельзя.
  `--flow builtin-backend` выбирает штатные стадии и работает и с файлом, и без него.

`harness flows <repo> [--flow NAME]` проверяет файл и печатает выбранный flow в JSON; без файла
команда печатает `{"source": "builtin"}`. `harness health` показывает тот же результат в проверке
`files.flows`. Role-стадиям нужны role manifests capability `backend-orchestration`; без них обе
проверки сообщают об этом явной ошибкой. Причины ошибок и способы исправления собраны в
[диагностике flow](../../guides/flow/troubleshooting.md).

## Где лежат схемы

- `.harness/project.schema.json`: схема `project.json`. В самом файле стоит `"$schema": "./project.schema.json"`.
- `.harness/orchestration/orchestration.schema.json`: схема `orchestration.json`. В файле стоит
  `"$schema": "./orchestration/orchestration.schema.json"`.
- `.harness/skill-profiles.schema.json`: схема `skill-profiles.json`. В файле стоит
  `"$schema": "./skill-profiles.schema.json"`.
- `.harness/flows.schema.json`: схема `flows.json`. В файле стоит `"$schema": "./flows.schema.json"`.
- `.harness/orchestration.example.json`: управляемый пример полной конфигурации. Его дрейф
  показывает `harness diff`.

По схемам редактор подсказывает поля и проверяет значения. Правила задают схема и валидатор
`harness health`, а пример их не задаёт.

## Как править безопасно

1. Правьте файл инструментом Edit или Write. Не используйте перенаправление shell и heredoc:
   правка Edit или Write видна в diff и не обходит проверку.
2. Оставляйте JSON валидным: UTF-8, без комментариев, без висячих запятых, с уникальными ключами.
3. Меняйте одну логическую группу полей за раз и проверяйте результат до следующей правки.
4. После правки запустите `python3 harness/bin/harness.py health <repo>` (или `harness health <repo>`,
   если CLI установлен). Проверка ничего не меняет, а при `fail` печатает причину и команду исправления.
5. Для `orchestration.json` дополнительно запустите `config validate` (см. ниже).
6. Если конфигурацию читает запущенный runtime, перезапустите `harness-runtime serve`: он держит
   конфигурацию в памяти.

## Проверка конфигурации

```bash {.ah-code-wrap}
python3 .harness/orchestration/coordinator.py --repo . config validate --json
python3 .harness/orchestration/coordinator.py --repo . config validate --canonical --json
python3 .harness/orchestration/coordinator.py --repo . config validate --fix --dry-run --json
```

| Команда | Что делает |
| --- | --- |
| `config validate --json` | Печатает диагностику: файл, JSON pointer, код, допустимые значения и безопасное полученное значение. Ничего не пишет. Невалидный конфиг даёт код 2. |
| `config validate --canonical --json` | Дополнительно отклоняет написание, которое требует нормализации, с кодом `config-noncanonical`. |
| `config validate --fix --dry-run --json` | Показывает diff безопасной нормализации enum-полей и не пишет файл. |
| `config validate --fix --json` | Записывает нормализацию транзакцией с резервной копией. |

При загрузке coordinator нормализует enum-поля только в памяти и предупреждает о каждом
исправлении. Файл при этом не меняется. ID, модели, пути и команды coordinator не нормализует.
Дубликат ключа, секрет и неоднозначное значение coordinator считает ошибками и не выбирает
последнее значение. Подробности в [обзоре оркестрации](../../backend-orchestration.md).

## Страницы раздела

- [project.json](project.md): все поля `.harness/project.json`. Язык, ветки, QA gate, трекер,
  тестовая зона, hook policy, story points, память.
- [Профили скиллов](skill-profiles.md): `.harness/skill-profiles.json`, профили для main checkout и
  ролей, зависимости скиллов и бюджет стартового контекста.
- [Интеграции](integrations.md): `.harness/integrations.json`, native-конфиги, `secret_refs` и `verify`.
- [Секреты и токены](secrets.md): доступ к модели, секреты интеграций, токены runtime и консоли.
- [Зависимости и окружение](environment.md): Python, uv, Git, Rust и runtime, Docker или Podman, окружение.
- [Контейнер](container.md): хост, образы, сеть, токен, проверки и типичные ошибки.

Настройки `orchestration.json` вынесены на вкладку «Оркестрация»:

- [orchestration.json](orchestration/index.md): обязательные поля, проверка и карта остальных страниц.
- [Роли и транспорт](orchestration/roles.md): профили провайдеров, планы назначения, языки
  общения и политика инструментов.
- [Политики](orchestration/policies.md): согласование, повторы, внимание, продолжение сессии,
  таймауты и preflight.
- [Политика доступа](orchestration/access.md): `access_policy`, `extensions` и связь с
  контейнерным исполнителем.
- [Верификация](orchestration/verification.md): команды QA, профили и планы проверки, Repo Map и
  Context Package.

[Настройка test-author](test-author.md) находится на вкладке «QA и тесты»: там поля, условия включения, причины
отказа и живая проверка.

## Смотрите также {#see-also}

- [project.json](project.md): с какого файла начать настройку.
- [Настройка проекта в консоли](../../console-configuration.md): те же поля в мастере с рекомендациями и версиями.
- [CLI и конфигурация](../../reference/cli.md): команды `health`, `diff` и `update` с флагами.
- [Политика и профили hooks](../../reference/hooks.md): как `hook_policy` меняет поведение проверок.
- [Troubleshooting](../../guides/troubleshooting.md): что означают ошибки конфигурации.
