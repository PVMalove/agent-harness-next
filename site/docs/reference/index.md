# Справочник

Справочник описывает команды CLI, субагентов проекта, метки процесса и термины. Сюда приходят за точным
именем или значением, а пошаговые сценарии описаны в [руководствах](../guides/index.md).

<div class="ah-cards ah-cards--four">
  <a class="ah-card" href="cli/">
    <span class="i">⌘</span>
    <b>CLI</b>
    <span>Команды установки, обновления и диагностики, их флаги и коды выхода.</span>
  </a>
  <a class="ah-card" href="../agents/">
    <span class="i">◆</span>
    <b>Агенты</b>
    <span>Субагенты проекта и инструкции по Git, трекеру, меткам и артефактам.</span>
  </a>
  <a class="ah-card" href="labels/">
    <span class="i">◇</span>
    <b>Метки</b>
    <span>Оси меток, правило одной метки состояния и переходы по пайплайну.</span>
  </a>
  <a class="ah-card" href="glossary/">
    <span class="i">≡</span>
    <b>Глоссарий</b>
    <span>Определения терминов и слова, которыми их не стоит заменять.</span>
  </a>
  <a class="ah-card" href="translations/">
    <span class="i">⇄</span>
    <b>Переводы</b>
    <span>Указатель русских текстов скиллов, hooks и инструкций агентов.</span>
  </a>
</div>

У скиллов и hooks есть свои вкладки: [каталог скиллов](../skills/index.md) с
[кратким указателем](skills.md) и [каталог hooks](../hooks/index.md) с описанием
[политики и профилей](hooks.md).

## Глоссарий

<div class="ah-ref-glossary" id="ah-ref-glossary">
  <div class="ah-ref-glossary-head">
    <div>
      <b>Все термины проекта</b>
      <span>Определения, английские эквиваленты и пометки, как эти понятия не стоит называть. Словарь для документации, CLI и конфигурации.</span>
    </div>
    <a class="md-button md-button--primary" href="glossary/">Открыть глоссарий</a>
  </div>
  <form class="ah-ref-glossary-search" action="glossary/" method="get" role="search">
    <input type="search" name="term" placeholder="Найти термин: capability, lease, supervisor…" aria-label="Поиск по глоссарию" autocomplete="off" spellcheck="false">
    <button type="submit">Найти</button>
  </form>
  <div class="ah-ref-glossary-links" role="group" aria-label="Категории терминов">
    <a href="glossary/?category=architecture">Архитектура и код <span>46</span></a>
    <a href="glossary/?category=files">Файловая система и рантайм <span>23</span></a>
    <a href="glossary/?category=tasks">Задачи и артефакты <span>46</span></a>
    <a href="glossary/?sort=az">По алфавиту А–Я</a>
  </div>
</div>

## Как это устроено

Команды [CLI](cli.md), которые читают или меняют проект, принимают путь к нему и не зависят от текущего каталога. Конфигурация
проекта задаёт строгий контракт: незнакомое поле считается ошибкой, его не пропускают молча. Поля описаны в
[настройках](../getting-started/settings/index.md).
