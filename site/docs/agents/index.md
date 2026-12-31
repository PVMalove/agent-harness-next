# Карта агентов и руководств

Здесь собраны инструкции, по которым работают агенты, и описания проектных субагентов.

Страницы artifacts, git-workflow, issue-tracker, test-author, triage-labels и worktrees соответствуют шаблонам
из `harness/project/instructions/`. Capability [`engineering-suite`](../harness-guide.md) разворачивает эти
шаблоны в `.harness/instructions/` вашего проекта, и агенты читают их оттуда. В том же каталоге лежат ещё три
инструкции, у которых нет отдельной страницы в этом разделе:

- `project-memory.md` — поиск по [памяти проекта](../concepts/memory.md);
- `container-executor.md` — [запуск проверок в контейнере](../getting-started/settings/container.md); этот файл
  ставит capability `backend-orchestration`;
- `agent-prompt.md` — разделы проекта по умолчанию об инвариантах архитектуры и дисциплине реализации. Доска
  задач [веб-консоли](../demo/index.md) вставляет их в «Agent prompt» тикета, если таких разделов нет в эпике.

Страницы `releases.md` и `console-web-home-checklist.md` относятся только к репозиторию самого harness. Они, эта
карта и описания субагентов в проект не копируются.

## Субагенты

Проектные субагенты из `harness/project/agents/`. Описания code-review-standards,
code-review-spec и pr-composer содержат название и локализацию, полный перевод манифеста и
контракты. Субагент test-author описан руководством: конфигурация, защита и контракт вызова. В меню его
страница находится во вкладке «QA и тесты» рядом с [руководством по TDD](../guides/tdd.md).

| Агент | Назначение |
| --- | --- |
| [code-review-standards](code-review-standards.md) | Ось Standards скилла `code-review`: соответствие стандартам репозитория и «запахи» Фаулера. |
| [code-review-spec](code-review-spec.md) | Ось Spec скилла `code-review`: полнота реализации и выход за рамки задачи. |
| [pr-composer](pr-composer.md) | Заполняет тело PR по шаблону проекта и возвращает путь к файлу. |
| [test-author](test-author.md) | Пишет один поведенческий Red-тест в защищённой тестовой зоне и запускает его через изолированный runner. |

## Процесс и Git

| Документ | Содержимое |
| --- | --- |
| [git-workflow](git-workflow.md) | Ветки, коммиты, PR и закрытие тикетов. |
| [issue-tracker](issue-tracker.md) | Работа с трекером issues. |
| [triage-labels](triage-labels.md) | Метки триажа и их цвета. |
| [worktrees](worktrees.md) | Параллельная работа в Git worktree. |

## Артефакты и релизы

| Документ | Содержимое |
| --- | --- |
| [artifacts](artifacts.md) | Временные артефакты и их размещение. |
| [releases](releases.md) | Выпуск версии и GitHub Release. |

## Приёмка

| Документ | Содержимое |
| --- | --- |
| [console-web-home-checklist](console-web-home-checklist.md) | Ручная приёмка Главной SPA веб-консоли. |

## Смотрите также {#see-also}

- [Карта скиллов и ролей](../skills/index.md): проектные скиллы и роли оркестрации по этапам работы.
- [Карта hooks](../hooks/index.md): какие действия агентов проверяют hooks.
- [Рабочий поток](../guides/workflow.md): порядок скиллов от идеи до merge.
- [Память проекта](../concepts/memory.md): поиск прошлых решений и исправлений.
- [Настройки project.json](../getting-started/settings/project.md): поля трекера, веток и проверок.
