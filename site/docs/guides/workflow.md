# Рабочий поток {#workflow-guide}

Маршрут зависит от состояния задачи. После реализации агент проверяет результат и публикует
issue-ветку. Агент открывает PR только после отдельного подтверждения, мерж делает человек.

## С чего начать {#entries}

- **Есть баг или небольшой тикет.** Запустите [`/triage`](../skills/triage.md), чтобы уточнить требования, блокеры и режим работы.
  Для тикета `afk` с меткой `pipeline::fast` используйте [/fast-implement](fast-implement.md).
  Если причину бага нужно сначала доказать, выберите [маршрут `/fix-bug`](#bug).
- **Есть идея или требования ещё неясны.** Начните с [/grilling](../skills/grilling.md).
  В существующем репозитории [/grill-with-docs](../skills/grill-with-docs.md) также записывает договорённости.
- **Работа большая и путь ещё не выбран.** [/wayfinder](../skills/wayfinder.md) помогает принять решения
  за несколько сессий. После согласования передайте результат в [`/to-spec`](../skills/to-spec.md).
- **Есть готовая спецификация.** [`/to-tickets`](../skills/to-tickets.md) разбивает её на независимые проверяемые задачи.

Если маршрут непонятен, [/ask-matt](../skills/ask-matt.md) поможет выбрать точку входа.

## Этапы и результат {#steps}

1. **Проработать идею.** Вы с агентом согласуете цель, границы и открытые вопросы.
2. **Записать спецификацию.** `/to-spec` сохраняет согласованную спецификацию локально,
   [`/publish-epic`](../skills/publish-epic.md) публикует её как эпик и создаёт integration-ветку.
3. **Подготовить тикеты.** `/to-tickets` предлагает разбивку, зависимости и оценки до публикации.
4. **Реализовать и проверить.** [`/implement`](implement.md) ведёт роли через гейты оркестрации.
   `/fast-implement` выполняет небольшую задачу в текущей сессии. [`/to-guide`](../skills/to-guide.md) готовит
   инструкцию для человека.
5. **Подготовить PR.** После публикации ветки отдельно вызовите
   [`/to-pull-requests`](../skills/to-pull-requests.md).
   Агент проверяет ветку и доказательства QA, затем спрашивает разрешение открыть PR. Мерж делает человек.

Готовому тикету не нужно заново проходить проектирование и спецификацию.

Когда эпик закрыт, вызовите [`/delivery-stats`](../skills/delivery-stats.md): скилл посчитает токены, оценку
стоимости и объём кода по каждому тикету эпика.

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>Какие команды ведут от каждой точки входа к merge и что пропускается.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Развернуть</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/workflow-entries.html" target="_blank" rel="noopener">Открыть отдельно ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/workflow-entries.html" title="Точки входа и пять шагов рабочего потока" loading="lazy"></iframe>
</figure>

## Проработка идеи {#idea}

[`/grill-me`](../skills/grill-me.md) подходит для обсуждения без репозитория. `/grill-with-docs` работает в существующем
проекте и сохраняет термины и решения. `/domain-modeling` помогает уточнить предметную область
в `CONTEXT.md`. ADR записывает согласованный архитектурный выбор, который трудно отменить.

Результат этапа: согласованные цель, границы и решения, на которые сможет опереться `/to-spec`.
Подробные вопросы и правила описаны в [каталоге скиллов](../skills/index.md).

## Спецификация {#spec}

`/to-spec` переносит решения из прожарки и использует одобренный Discovery Context. Подтвердите
путь к спецификации и проверки. Для новых развилок выберите вариант из матрицы. При открытых
блокерах можно явно запросить черновик. Затем вызовите `/publish-epic`: он
публикует эпик и [готовит integration-ветку](../agents/git-workflow.md) перед декомпозицией на дочерние тикеты.

## Тикеты {#tickets}

Каждый тикет должен давать проверяемый результат. Зависимость нужна, если работе нужен результат
другого тикета. Если тикеты меняют одни файлы, это ещё не блокировка.

`/to-tickets` согласовывает разбивку и оценки, затем публикует задачи. Метки `hitl` и `afk` определяют
исполнителя. Тикет `afk` получает ещё `pipeline::fast` или `pipeline::full`: метка задаёт маршрут. Готовая
задача получает `status::ready`, задача с открытым блокером получает `status::blocked`. Полный список значений
описан в разделе [«Метки»](../reference/labels.md).

<figure class="ah-diagram">
  <div class="ah-diagram-bar">
    <figcaption>Как тикет проходит метки <code>status::ready</code>, <code>status::in-progress</code> и <code>status::blocked</code>.</figcaption>
    <button class="ah-diagram-expand" type="button" aria-haspopup="dialog">Развернуть</button>
    <a class="ah-diagram-open" href="../../assets/diagrams/ticket-status.html" target="_blank" rel="noopener">Открыть отдельно ↗</a>
  </div>
  <iframe class="ah-diagram-frame" data-theme-sync src="../../assets/diagrams/ticket-status.html" title="Метка состояния тикета" loading="lazy"></iframe>
</figure>

## Исправление бага {#bug}

[/fix-bug](fix-bug.md) ведёт баг отдельным bugfix batch, потому что сначала нужно доказать
причину. Команда работает только в проекте с `backend-orchestration`; без неё используйте
`/fast-implement`. Если причина ещё не ясна, начните с [/diagnosing-bugs](../skills/diagnosing-bugs.md):
скилл строит красную петлю обратной связи и находит причину до правки кода.

1. **Красный тест.** Роль `diagnostician` пишет тест, который воспроизводит баг. На base тест обязан
   падать: тест, зелёный на base, отклоняется.
2. **Причина.** Developer стартует только после решения `confirm-cause`. Политика `auto` принимает его
   сама, если причина совпала с RCA тикета; hotfix всегда ждёт человека.
3. **Исправление.** Developer исправляет код, исправление проходит ревью, стадия `changelog` добавляет
   фрагмент `patch`/`Fixed`, затем идут QA и publish.

## Контекст для ролей {#discovery}

Если включена `backend-orchestration`, coordinator готовит для роли [Context Package](../concepts/context.md):
закреплённый набор исходников, тестов и решений. Перед отправкой роли он проверяет, не устарел ли пакет.
Порядок настройки и запуска описан в [руководстве по оркестрации](../backend-orchestration.md).

<span id="next"></span>

## Смотрите также {#see-also}

- [/implement](implement.md): как coordinator ведёт тикет через роли и гейты.
- [/fast-implement](fast-implement.md): как небольшой тикет проходит за одну сессию.
- [Примеры целиком](examples.md): те же маршруты на конкретных задачах.
- [QA gate и Release Gate](qa-gate.md): что проверяется до PR и перед merge.
- [Git workflow](../agents/git-workflow.md): правила веток, коммитов и PR, которым следует агент.
- [Troubleshooting](troubleshooting.md): что делать, если hook или команда отказали.
