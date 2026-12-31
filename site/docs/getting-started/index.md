# Быстрый старт

Agent Harness Next устанавливает в проект скиллы, hooks и контекстные документы одним snapshot,
который можно проверить. После установки проект не зависит от репозитория harness: скиллы и hooks
работают через встроенные механизмы Claude Code, Codex и Gemini CLI, а оркестрация хранит состояние в
локальном runtime store, который ведёт Rust runtime.

!!! note "Ранний доступ"

    Сайт описывает текущую версию, но поведение и флаги ещё меняются. Перед установкой в рабочий
    проект сделайте резервную копию и проверьте требования.

## Начать с агентом {#agent-setup}

[Новый проект](../skills/start-project.md) · [Существующий проект](../skills/integrate-project.md) · [Уточнение идеи](../skills/grilling.md) · [Термины и ADR](../skills/vendor/domain-modeling.md).

??? quote ah-skill-text "Промпт для агента: начать новый проект"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Read and invoke the installed start-project skill; do not duplicate or bypass its phases.
    If it cannot be located, report the missing skill instead of simulating it.
    Start with the idea: goal, users, recurring work, project type and stack constraints.
    Follow Shape to decide whether to stay in conversation, write a brief, seed a repository or
    assemble a harness. Ask before creating a repository; do not assume software or choose a stack.
    For an approved seed, agree on structure, CONTEXT.md terminology and first ADRs for stack,
    branching and QA. Record only confirmed decisions with sources; leave open choices explicit.
    For approved harness assembly, choose capability, language, branch pattern, actual QA commands
    and project.json from evidence and answers. Keep phases independently reviewable.

    --8<-- "agent-prompt.txt:finish"
    ```

??? quote ah-skill-text "Промпт для агента: подключить существующий проект"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Read and invoke the installed integrate-project skill; do not duplicate its workflow.
    If unavailable, report the missing skill instead of pretending to invoke it.
    Audit read-only first: manifests, actual build/test commands, CI, branches, domain, existing
    AI instructions/configuration, ADR conventions and installed harness state. Preserve live work.
    Present findings, conflicts and the proposed installation manifest; wait for confirmation.
    Offer optional decision-history reconstruction separately when useful. Read that skill's
    RECONSTRUCT-HISTORY.md only for the approved investigation; do not invent reasons from code.
    Each proposed ADR needs evidence/source links; label uncertainty and obtain consent before
    writing inferred decisions. Create or extend the existing ADR convention and CONTEXT.md.
    Only after the approved audit/manifest, install the selected capability without replacing
    unrelated native settings. Configure project.json with discovered QA commands, not guesses.

    --8<-- "agent-prompt.txt:finish"
    ```

## Путь установки

Выберите сборку, и схема покажет, какой snapshot попадёт в проект. На узлы можно нажимать.

<div class="ah-flow" id="ah-install-flow">
  <div class="ah-core-scroll"><div class="ah-core is-fit" id="ah-install-map"></div></div>
  <div class="ah-flow-note" id="ah-install-note" aria-live="polite">
    <b>Выберите сборку</b>
    <span>Нажмите на capability или на любой узел схемы.</span>
  </div>
</div>

## Требования

| Компонент | Требование |
| --- | --- |
| Python | 3.12 или новее |
| Git | Каталог проекта уже Git-репозиторий |
| Runtime | Claude Code, Codex или Gemini CLI: скиллы и hooks подключаются их встроенными механизмами. Hooks есть и для Antigravity и Grok Build, список клиентов даёт [обнаружение skills](../runtime-discovery.md) |
| ОС | Linux. На Windows нужен поддерживаемый runtime, связь с ним идёт через named pipe |
| `uv` | Нужен консоли и локальным проверкам harness. Без него health показывает `environment.uv: fail` |
| `harness-runtime` | Нужен backend-оркестрации. Для сборки из исходников нужен Rust 1.100.1 или новее |
| Опционально | Docker или rootless Podman для [контейнерного worker и QA](settings/container.md) |

Зависимости вашего проекта harness не устанавливает. Подготовьте их сами по
[руководству по окружению](settings/environment.md).

## 1. Установите глобальный слой

Глобальный слой ставится один раз на машину. Это минимальный профиль инструкций и скиллы
`start-project` и `integrate-project`. Параметр `--runtime` можно повторять. Кроме клиентов из примера, он
принимает `antigravity`, `kimi`, `opencode` и `hermes`.

```bash {.ah-code-wrap}
python3 bin/install-global.py --target-home "$HOME" \
  --runtime claude --runtime codex --runtime gemini
```

`--check` показывает статус и ничего не записывает. `--replace-conflicts` заменяет конфликтующие
файлы и сохраняет их резервные копии. MCP, модели, плагины, credentials и permissions установщик
не трогает.

### Команда `harness`

`--cli` ставит команду `harness` в `~/.local/bin` (`harness.cmd` в Windows). Каталог должен быть
в `PATH`; если его там нет, установщик напоминает об этом. Команда запускает
`harness/bin/harness.py` того клона, из которого запущен установщик. Держите для этого отдельный
клон, в котором не ведётся разработка, например `~/.local/share/agent-harness`. Тогда смена веток в
клоне для разработки не меняет код, которым обновляются проекты.

```bash {.ah-code-wrap}
python3 ~/.local/share/agent-harness/bin/install-global.py --target-home "$HOME" --cli
```

[Руководство по обновлению](../guides/update.md) описывает, как потом обновлять клон и проекты и что
разрешить песочнице агента.

??? quote ah-skill-text "Промпт для агента: глобальный слой"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Locate bin/install-global.py in the actual harness source and inspect --help.
    Inspect --check before proposing installation. Ask which runtime(s) and target home are needed;
    --runtime is repeatable. Show the exact command and global-file effects, then obtain approval.
    After approval run that installation and check status again. Do not replace conflicts without
    separate approval; explain the documented backup behavior. Do not configure credentials/MCP.

    --8<-- "agent-prompt.txt:finish"
    ```


## 2. Подключите harness к проекту

Новый проект удобнее начинать скиллом `start-project`, существующий подключайте скиллом
`integrate-project`: он сначала изучает соглашения репозитория, а потом встраивает harness.

Чтобы установить harness в Git-репозиторий напрямую, выполните:

```bash {.ah-code-wrap}
python3 harness/bin/harness.py init /path/to/repository \
  --capability engineering-suite \
  --project-type software --stack python --base-branch main --language ru \
  --qa-gate-command "make test"
```

Если в проекте уже есть свои скиллы, используйте `adopt`. Он сохраняет всё, что не входит в
выбранную capability. Если имя скилла из capability уже занято, `adopt` завершается ошибкой и
печатает список конфликтов. `--replace-conflicts` заменяет конфликтующие каталоги без резервной
копии, поэтому сначала проверьте список.

```bash {.ah-code-wrap}
python3 harness/bin/harness.py adopt /path/to/repository \
  --capability engineering-suite --replace-conflicts
```

Capability задаёт состав snapshot. Выберите одну сборку.

| Capability | Что добавляет |
| --- | --- |
| `project-foundation` | Доменно-нейтральная база по умолчанию: дизайн, research, handoff, язык проекта. |
| `mattpocock-suite` | Полный upstream-набор, закреплённый на проверенном коммите. |
| `engineering-suite` | Поверх `mattpocock-suite`: инженерный workflow, эпики и тикеты, триаж, review по двум осям, `qa-gate`, подготовка PR. |
| `backend-orchestration` | Поверх `engineering-suite`: coordinator, роли, briefs, worktrees, ledger и QA lane. |

<span id="standards"></span>К сборке можно добавить [инженерные стандарты](../guides/standards-library.md), повторив `--capability`. Без них сборка работает
полностью.

| Дополнение | Что добавляет |
| --- | --- |
| `standards-core` | Скилл `standards`, правила по архитектуре и общим технологиям, шаблоны. |
| `standards-python` | Поверх `standards-core`: правила для Python. |
| `standards-csharp` | Поверх `standards-core`: правила для C#. |

??? quote ah-skill-text "Промпт для агента: подключить harness"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Determine whether the repository is new, established or already harnessed. Recommend the
    installed start-project, integrate-project or an explicit CLI installation based on that state.
    Inspect harness --help; ask unresolved capability, project type, stack, base branch, language
    and QA commands. Show install/adopt effects and conflicts. Execute only the approved command;
    do not silently use --replace-conflicts or overwrite project configuration.

    --8<-- "agent-prompt.txt:finish"
    ```


## 3. Проверьте установку: health

`health` проверяет установку и окружение. Без флагов он ничего не меняет. Запускайте его после
`init`, `adopt` или `update`, после клонирования проекта и когда агент не находит скиллы.

```bash {.ah-code-wrap}
python3 harness/bin/harness.py health /path/to/repository
python3 harness/bin/harness.py health /path/to/repository --fix
python3 harness/bin/harness.py health /path/to/repository --online
python3 harness/bin/harness.py health /path/to/repository --json
```

| Флаг | Что делает |
| --- | --- |
| без флагов | Проверяет локально файлы, каталоги, окружение и Repo Map. |
| `--fix` | Создаёт отсутствующие каталоги `.harness/`, перегенерирует устаревший registry скиллов, каталоги профилей скиллов и индекс стандартов, дополняет настройки hooks блоком test-author. Системные настройки и worktree не трогает. |
| `--online` | Добавляет проверки трекера: авторизацию `gh`/`glab`, доступность origin, права и метки. Без флага выполняется только локальная `tracker.project`, остальные проверки `tracker.*` пропускаются. Вместе с `--fix` создаёт недостающие метки. |
| `--json` | Печатает машиночитаемый отчёт `schema_version: 1`. |

Каждая строка помечена `✅` ok, `⚠️` warn, `❌` fail или `-` skipped. При `fail` команда печатает
причину и команду исправления. Группа «Оркестрация» появляется только с `backend-orchestration`.
В ней видны runtime, ledger, незавершённые batch, dispatch без активности и неучтённые worktree.

??? quote ah-skill-text "Промпт для агента: проверить health"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Run the installed local harness health for the exact repository; this does not require online
    checks. Explain ok/warn/fail/skipped and their concrete consequences, without copying secrets.
    Propose fixes one group at a time. Ask before --fix, inspect its effects, then run only approved
    repairs and recheck. Do not use --online without consent; tracker login and permission changes
    remain the user's actions. A skipped check is not a passed check.

    --8<-- "agent-prompt.txt:finish"
    ```


## 4. Первая задача {#4}

Работа идёт тикетами. Перед первым тикетом один раз вызовите в агенте
[`/setup-labels`](../skills/setup-labels.md): скилл создаст метки в трекере. Затем передайте тикет в
[`/triage`](../skills/triage.md), чтобы уточнить требования и поставить метки. Они задают маршрут:

| Метки тикета | Команда | Как идёт работа |
| --- | --- | --- |
| `afk`, `pipeline::fast` | [`/fast-implement`](../guides/fast-implement.md) | Агент выполняет небольшую задачу за один проход в текущей сессии. |
| `afk`, `pipeline::full` | [`/implement`](../guides/implement.md) | Роли проходят гейты от плана до QA. Нужна `backend-orchestration`. |
| `hitl` | [`/to-guide`](../skills/to-guide.md) | Агент готовит руководство, а код пишет человек. |

Когда ветка готова, вызовите [`/to-pull-requests`](../skills/to-pull-requests.md): PR откроется после вашего подтверждения, а мерж
делаете вы. [Рабочий поток](../guides/workflow.md) описывает путь от идеи до PR.

Состояние установки показывают команды:

```bash {.ah-code-wrap}
python3 harness/bin/harness.py list /path/to/repository     # установленные скиллы
python3 harness/bin/harness.py diff /path/to/repository     # расхождения с версией harness
python3 harness/bin/harness.py console /path/to/repository  # задачи и отчёты, beta, нужен uv
```

Команды на каждый день собраны на странице [«Полезные команды»](../guides/commands.md), полный список ведёт
[справочник CLI](../reference/cli.md).

??? quote ah-skill-text "Промпт для агента: первые команды"

    ```text
    --8<-- "agent-prompt.txt:begin"

    Explain list and diff from the installed CLI and use them to show current state.
    Ask which next operation is wanted: update, cleanup preview or console. Preview update changes
    and cleanup's deletion set; update and cleanup --apply need explicit confirmation.
    Explain console first-run uv downloads and that its bootstrap URL contains a credential;
    do not print that URL in reports. Do not start services or perform cleanup just to demonstrate.

    --8<-- "agent-prompt.txt:finish"
    ```


## 5. Runtime {#runtime}

Раздел нужен, если установлена `backend-orchestration`: её состояние хранит отдельный процесс
`harness-runtime serve`. [Руководство по оркестрации](../guides/orchestration/setup.md#runtime)
описывает, как создать runtime store, запустить runtime и настроить сервис `systemd`.

## 6. Повседневная работа {#daily-work}

Когда первая задача готова, пригодятся страницы об отдельных процессах:

- [Исправление бага](../guides/fix-bug.md){#fix-bug}: команда `/fix-bug` сначала доказывает причину
  красным тестом, затем меняет код.
- [Свой pipeline](../guides/custom-flows.md): как добавить роль, скилл или стадию к штатному порядку.
- [Мутационный QA](../guides/mutation-qa.md): проверка того, что тесты замечают ошибки в коде.
- [Выпуск релиза](../guides/release.md){#release}: фрагменты changelog, команда `/release` и
  публикация. Файлы версии задаёт [объект `release`](settings/project.md#release).
- [FMEA](../concepts/fmea.md){#fmea-rca} и [остановка с RCA](../concepts/error-stops.md): что агент
  восстанавливает сам и когда зовёт человека.

## Смотрите также {#see-also}

- [Как устроен Harness](../harness-guide.md): что именно вы установили и как части связаны.
- [Рабочий поток](../guides/workflow.md): путь задачи от идеи до merge.
- [Настройки проекта](settings/index.md): какие файлы настроить после установки.
- [Обновление](../guides/update.md): как перейти на новую версию и сохранить свои правки.
- [Веб-консоль](../demo/index.md): задачи, оркестрация и отчёты в браузере.
- [Troubleshooting](../guides/troubleshooting.md): тексты ошибок установки и что с ними делать.
