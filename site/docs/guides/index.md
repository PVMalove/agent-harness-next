# Руководства

Выберите маршрут для задачи или найдите главу по названию. Первые три группы — главы этой вкладки, остальные ведут к основным страницам соседних вкладок. Установку описывает [Быстрый старт](../getting-started/index.md), а у [скиллов](../skills/index.md) и [hooks](../hooks/index.md) есть свои каталоги.

<div data-ah-directory>
  <div class="ah-ref-glossary">
    <div class="ah-ref-glossary-head">
      <div>
        <b>Все руководства</b>
        <span>Главы по маршрутам, командам и темам. Поиск фильтрует карточки ниже.</span>
      </div>
    </div>
    <form class="ah-ref-glossary-search" role="search">
      <input type="search" aria-label="Найти главу руководства" placeholder="Найти главу: implement, QA, worktree…" autocomplete="off" spellcheck="false">
      <button type="submit">Найти</button>
      <button type="button" data-ah-clear>Сбросить</button>
    </form>
    <p role="status" aria-live="polite"></p>
  </div>

  <section data-ah-group>
    <h2>Ежедневная работа</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="workflow/">
        <span class="i">→</span>
        <b>Рабочий поток</b>
        <span>Выбор маршрута по состоянию задачи: этапы, артефакты и следующий шаг.</span>
      </a>
      <a class="ah-card" data-ah-entry href="implement/">
        <span class="i">⌘</span>
        <b>/implement</b>
        <span>Полный маршрут тикета: роли, гейты и независимый QA.</span>
      </a>
      <a class="ah-card" data-ah-entry href="fast-implement/">
        <span class="i">⚡</span>
        <b>/fast-implement</b>
        <span>Небольшой тикет в текущей сессии без отдельного batch.</span>
      </a>
      <a class="ah-card" data-ah-entry href="fix-bug/">
        <span class="i">✕</span>
        <b>/fix-bug</b>
        <span>Дефект: сначала красный тест и причина, затем исправление.</span>
      </a>
      <a class="ah-card" data-ah-entry href="examples/">
        <span class="i">▣</span>
        <b>Примеры целиком</b>
        <span>Сквозные сценарии на конкретных задачах.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../harness-guide/">
        <span class="i">✦</span>
        <b>Как устроен Harness</b>
        <span>Из чего состоит установка и какие проверки она добавляет.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Стандарты</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="standards-library/">
        <span class="i">§</span>
        <b>Библиотека инженерных стандартов</b>
        <span>Правила архитектуры и кода для ролей, их выбор и поиск.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Диагностика и команды</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="commands/">
        <span class="i">›</span>
        <b>Полезные команды</b>
        <span>Готовые команды CLI и координатора по задачам.</span>
      </a>
      <a class="ah-card" data-ah-entry href="troubleshooting/">
        <span class="i">⌁</span>
        <b>Troubleshooting</b>
        <span>Тексты отказов, их причины и следующие действия.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Flow</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="custom-flows/">
        <span class="i">⑃</span>
        <b>Обзор и устройство flow</b>
        <span>Скиллы, роли, назначения и граф стадий.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/build/">
        <span class="i">✎</span>
        <b>Свои скиллы и pipeline</b>
        <span>Собрать свой flow по шагам.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/ready-made/">
        <span class="i">▤</span>
        <b>Встроенные и готовые flow</b>
        <span>Какие flow можно взять без правок.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/multiple/">
        <span class="i">⑂</span>
        <b>Несколько flow в проекте</b>
        <span>Разные стадии для разных тикетов одного репозитория.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/mutation-qa/">
        <span class="i">⊗</span>
        <b>Flow и мутационный QA</b>
        <span>Где в своём flow выполняется мутационная проверка.</span>
      </a>
      <a class="ah-card" data-ah-entry href="flow/troubleshooting/">
        <span class="i">?</span>
        <b>Диагностика flow</b>
        <span>Ошибки графа и остановки стадий.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Оркестрация</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../backend-orchestration/">
        <span class="i">⊕</span>
        <b>Обзор оркестрации</b>
        <span>Координатор, роли, batch и гейты.</span>
      </a>
      <a class="ah-card" data-ah-entry href="orchestration/setup/">
        <span class="i">⚙</span>
        <b>Включение и конфигурация</b>
        <span>Первый запуск, runtime и orchestration.json.</span>
      </a>
      <a class="ah-card" data-ah-entry href="orchestration/run/">
        <span class="i">▶</span>
        <b>Запуск и отчёты</b>
        <span>Dispatch ролей, их статус и отчёты.</span>
      </a>
      <a class="ah-card" data-ah-entry href="orchestration/recovery/">
        <span class="i">↺</span>
        <b>Восстановление</b>
        <span>Что делать после остановки batch.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>QA и тесты</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="tdd/">
        <span class="i">✓</span>
        <b>TDD</b>
        <span>Красный — зелёный — рефакторинг и независимые ожидания.</span>
      </a>
      <a class="ah-card" data-ah-entry href="qa-gate/">
        <span class="i">◈</span>
        <b>QA gate и Release Gate</b>
        <span>Локальный QA, clean-room проверка и публикация.</span>
      </a>
      <a class="ah-card" data-ah-entry href="mutation-qa/">
        <span class="i">⊗</span>
        <b>Мутационный QA</b>
        <span>Проверка того, что тесты замечают ошибки в коде.</span>
      </a>
      <a class="ah-card" data-ah-entry href="code-review/">
        <span class="i">◇</span>
        <b>Code review</b>
        <span>Ревью по стандартам и спецификации до QA.</span>
      </a>
      <a class="ah-card" data-ah-entry href="review-benchmark/">
        <span class="i">◎</span>
        <b>Review benchmark</b>
        <span>Стенд, который измеряет качество ревью.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Контекст</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../concepts/context/">
        <span class="i">▥</span>
        <b>Context Package</b>
        <span>Что роль получает на вход и как это фиксируется.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/repo-map/">
        <span class="i">⌗</span>
        <b>Repo Map</b>
        <span>Карта символов и связей репозитория.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/memory/">
        <span class="i">◌</span>
        <b>Память проекта</b>
        <span>Локальный поиск по разрешённым источникам.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/mcp/">
        <span class="i">⇄</span>
        <b>MCP-сервер</b>
        <span>Доступ агента к данным harness через MCP.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Проект и релизы</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../architecture/">
        <span class="i">△</span>
        <b>Архитектура</b>
        <span>Слои, владельцы данных и границы доверия.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../concepts/worktrees/">
        <span class="i">◫</span>
        <b>Worktrees</b>
        <span>Отдельный каталог и ветка для каждой задачи.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../skills/delivery-stats/">
        <span class="i">◔</span>
        <b>Статистика поставки</b>
        <span>Команда /delivery-stats: сколько работы ушло на закрытый эпик.</span>
      </a>
      <a class="ah-card" data-ah-entry href="release/">
        <span class="i">⬆</span>
        <b>Выпуск версии</b>
        <span>Фрагменты changelog, версия и публикация релиза.</span>
      </a>
      <a class="ah-card" data-ah-entry href="update/">
        <span class="i">↻</span>
        <b>Обновление</b>
        <span>Новая версия harness: просмотр изменений, запись и проверка.</span>
      </a>
      <a class="ah-card" data-ah-entry href="upgrade-2-0/">
        <span class="i">⇪</span>
        <b>Миграция на 2.0</b>
        <span>Обновление с 1.x, migrate и откат.</span>
      </a>
    </div>
  </section>

  <section data-ah-group>
    <h2>Веб-консоль</h2>
    <div class="ah-cards ah-cards--four">
      <a class="ah-card" data-ah-entry href="../demo/">
        <span class="i">▢</span>
        <b>Веб-консоль</b>
        <span>Задачи, оркестрация, отчёты и ожидающие решения в браузере.</span>
      </a>
      <a class="ah-card" data-ah-entry href="../console-configuration/">
        <span class="i">⚙</span>
        <b>Настройка в консоли</b>
        <span>Мастер настройки проекта с рекомендациями и версиями.</span>
      </a>
    </div>
  </section>

  <div data-ah-directory-art>
    <p class="ah-core-hint">Полный маршрут от идеи к PR. Выберите этап для пояснения.</p>
    <div class="ah-flow" id="ah-guide-diagram"><div class="ah-core-flow" id="ah-guide-flow"></div><div class="ah-flow-note" id="ah-guide-note" aria-live="polite"></div></div>
  </div>
</div>
