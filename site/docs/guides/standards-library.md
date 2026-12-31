# Библиотека инженерных стандартов

Библиотека стандартов даёт архитектору, разработчику и ревьюеру один проверяемый набор правил по
архитектуре и коду. Стандарты лежат в проекте, harness отбирает из них подходящие по языку, технологиям и
масштабу проекта и кладёт роли в [Context Package](../concepts/context.md). Облачные сервисы для этого не нужны.

Библиотека хранит нормы, а не историю. Прошлые решения и отчёты ищет другая функция,
[память проекта](../concepts/memory.md).

## Что входит {#contents}

Стандарты подключают отдельными capability. Их добавляют к любой сборке, повторив флаг `--capability`:

| Capability | Содержимое |
| --- | --- |
| `standards-core` | Скилл `standards`, документы по архитектуре и общим технологиям, шаблоны |
| `standards-python` | Поверх `standards-core`: правила для Python |
| `standards-csharp` | Поверх `standards-core`: правила для C# |

Документы попадают в `.harness/standards/`, список с идентификаторами — в `.harness/standards/INDEX.md`. У
каждого документа есть язык, технологии, уровень (`core`, `production` или `highload`) и зрелость. Документ со
зрелостью `theory-only` не подтверждён кодом, поэтому агент считает его предупреждением, а не требованием.

Как подключить capability к уже настроенному проекту, описано в руководстве [«Обновление»](update.md).

## Как стандарты попадают к ролям {#roles}

1. Coordinator собирает Context Package и отбирает стандарты по настройкам проекта.
2. Если стандарты не помещаются в бюджет, лишние поставляемые документы отбрасываются, начиная с самого
   высокого уровня. Локальные стандарты проекта остаются. Если в бюджет не помещаются даже они, сборка пакета завершается ошибкой.
3. Роль читает из пакета правила, предназначенные для неё. [Code review](code-review.md) проверяет их по оси Standards отдельно от
   спецификации.

В обычной сессии без coordinator агент находит правила скиллом `standards`: читает индекс и запускает поиск.

<span id="harnessprojectjson"></span>

## Настроить отбор {#settings}

Отбор задаёт файл `.harness/standards.json`. Установщик его не создаёт: пока файла нет, действуют значения по
умолчанию. Рядом лежит схема `.harness/standards.schema.json`, по ней редактор подсказывает поля. Файл можно
править и в [консоли](../console-configuration.md), на вкладке «Настройки → Стандарты».

```json
{
  "$schema": "./standards.schema.json",
  "languages": ["any", "python"],
  "technologies": ["postgresql", "kafka"],
  "scale_profile": "production",
  "context_package": {"max_tokens": 4000}
}
```

| Поле | Значение | По умолчанию |
| --- | --- | --- |
| `languages` | Языки проекта: `any`, `python`, `csharp`. Документы без привязки к языку отбираются всегда, а правила для Python и C# роли получат, только если язык назван здесь | `["any"]` |
| `technologies` | Технологии проекта из закрытого списка схемы, например `postgresql`, `redis`, `kafka`, `docker` | пусто |
| `custom_technologies` | Свои имена технологий для локальных стандартов | пусто |
| `scale_profile` | Наибольший уровень документов: `core`, `production` или `highload` | `core` |
| `architecture` | Стиль сервиса: `monolith`, `modular-monolith` или `microservices` | не задан |
| `context_package.max_tokens` | Бюджет стандартов в Context Package, в токенах | `4000` |
| `rag.enabled` | Предупреждать в `harness health`, если кэша поиска нет | `false` |
| `rag.vector` | Предупреждать в `harness health`, если нет модели векторного поиска | `false` |
| `rag.top_k` | Сколько документов возвращает поиск | `5` |
| `rag.min_similarity` | Минимальная близость по смыслу, от 0 до 1. Действует только в векторном поиске | `0.0` |
| `rag.max_tokens` | Бюджет найденных стандартов, в токенах | `4000` |
| `rag.model` | Модель эмбеддингов, если нужна не модель по умолчанию | не задана |

Объект `standards_rag` в [project.json](../getting-started/settings/project.md) на поиск не влияет: harness
проверяет только его форму.

После правки проверьте файл и документы:

```bash
harness standards validate .
```

## Свои стандарты {#local}

Стандарты проекта лежат в `.harness/standards/local/`. `harness update` их не перезаписывает. Локальный документ
может быть самостоятельным или переопределять поставляемый через поле `overrides`:

| Режим | Что делает | Когда выбирать |
| --- | --- | --- |
| `replace` | Полностью заменяет поставляемый документ | Проект живёт по другому правилу |
| `extend` | Добавляет к поставляемому документу правила, исключения, примеры и антипаттерны проекта | Правило подходит, но его нужно уточнить |

Исключение из правила в режиме `extend` обязано ссылаться на архитектурное решение проекта.

1. Скопируйте шаблон из `.harness/standards/_templates/` и напишите документ.
2. Проверьте его: `harness standards validate . --file <путь>`.
3. Зафиксируйте локальные документы: `harness standards lock-local .`. Команда записывает хэши в
   `.harness/overlays/standards-local.lock`.

Когда обновление меняет документ, который вы дополнили, `harness health` сообщает `stale_extension`. Перечитайте
новую версию и подтвердите, что дополнение по-прежнему верно:

```bash
harness standards verify-local . <id>
```

<span id="cli"></span>

## Найти правило {#search}

```bash
harness standards search . "обработка ошибок и retry"
harness standards search . "retry" --language python --technology kafka --top-k 3
```

Фильтры `--audience`, `--language`, `--technology` и `--scale-profile` сужают выбор для одного запроса.
`--json` печатает результат для скриптов.

Поиску нужен кэш. Его строит команда:

```bash
harness standards index . --rebuild-cache
```

Без флага `--rebuild-cache` команда обновляет только `INDEX.md`. Кэш лежит в `.harness/.sandboxes/cache/standards/`
и в Git не попадает.

## Включить векторный поиск {#vector}

По умолчанию поиск полнотекстовый (`fts5_fallback`). Гибридный режим (`hybrid`) дополнительно находит тексты,
близкие по смыслу. Ему нужны пакеты и модель, они скачиваются один раз:

```bash
harness standards rag-runtime-install
harness standards rag-install .
harness standards index . --rebuild-cache
```

- `rag-runtime-install` ставит `onnxruntime`, `tokenizers` и `numpy` закреплённых версий в тот Python, которым
  запущен `harness`. Выполняйте команду в том же окружении, в котором потом ищете, например при активированном
  виртуальном окружении. Системный Python, защищённый от изменений, команда не трогает.
- `rag-install` скачивает модель `intfloat/multilingual-e5-small` в локальный кэш и сверяет её с закреплённым
  SHA-256. Модель работает на процессоре, в Git её веса не попадают.

Если пакетов или модели нет, поиск не останавливается: он работает в режиме `fts5_fallback`.

`harness standards eval .` измеряет качество поиска на контрольном наборе запросов. Набор вы готовите сами: harness
его не устанавливает. По умолчанию команда читает `tests/standards/golden_standards.json` в проекте, другой файл
задаёт флаг `--dataset`. Команда завершается ошибкой, если полнота первых пяти результатов ниже `--min-recall` (по умолчанию `0.75`) или доля лишних выше `--max-noise`
(по умолчанию `0.5`).

## Проверить состояние {#health}

Если стандарты подключены, [`harness health`](../reference/cli.md) показывает группу проверок:

| Проверка | Что проверяет | Как исправить |
| --- | --- | --- |
| `standards.config` | `.harness/standards.json` соответствует схеме | Исправьте названное поле |
| `standards.catalog` | Документы целы, дополнения не устарели | `harness standards verify-local . <id>` |
| `standards.index` | `INDEX.md` соответствует документам | `harness health . --fix` |
| `standards.rag` | Кэш поиска есть и не устарел | `harness standards index . --rebuild-cache` |
| `standards.rag_model` | Модель и пакеты векторного поиска на месте | `harness standards rag-install .` или `rag-runtime-install` |

## Смотрите также {#see-also}

- [Context Package](../concepts/context.md): что ещё, кроме стандартов, получает роль.
- [Code review](code-review.md): как правила превращаются в замечания.
- [Настройка в консоли](../console-configuration.md): как править `standards.json` в форме.
- [Обновление](update.md): как добавить capability и что происходит с локальными файлами.
- [Скилл architect](../skills/architect.md): как архитектор опирается на стандарты в плане.
