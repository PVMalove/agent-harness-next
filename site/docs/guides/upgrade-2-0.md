# Миграция с 1.x на 2.0

Здесь описано, как перевести проект с Agent Harness Next 1.x на 2.0.0 и как вернуться на 1.x. Если проект
уже на 2.x, нужно обычное [обновление](update.md).

## Что меняется

- **Оркестрации нужен [Rust runtime](../architecture/runtime.md).** Состояние оркестрации хранится в
  runtime store `state/runtime.db`, и пишет в него только процесс `harness-runtime serve`. Если runtime
  недоступен, команда отвечает `runtime_unavailable` с кодом 2.
- **`ledger.json` получает `version: 4`.** Эту версию записывает `harness-runtime migrate` в точке
  фиксации cutover. После этого установка 1.x отказывает с кодом 2.
- **До migrate coordinator 2.0.0 работает на файловом ledger.** Он продолжает вести batch на
  `ledger.json` версии 3. Новый ledger он не создаёт: проект без состояния оркестрации получает
  runtime store командой `harness-runtime init` (ниже).
  Контейнерный QA, [docker-исполнитель](../getting-started/settings/container.md), команды
  `recovery` и operational hold работают только на runtime store: в файловой эпохе они завершаются с
  кодом 2, а remedy называет `harness-runtime migrate`.
- **Migrate и откат выполняет человек.** Обе команды требуют human approval. Агент их не запускает.

Проекту без состояния оркестрации (нет `.harness/orchestration/state/ledger.json`) миграция не
нужна. После `harness update` человек один раз создаёт ему runtime store:

```bash
harness-runtime init --repo <repo> \
  --approved-by <человек> --approved-at <время RFC 3339> --reason <текст>
```

`init` проверяет approval так же, как `migrate`, и отказывает с кодом 2, если в state-каталоге уже
есть ledger. Coordinator на таком проекте файловый ledger не создаёт: без `init` команды
`batch create` и `ledger reset` завершаются с кодом 2 и называют эту команду в remedy.

## Перед обновлением

1. Возьмите harness 2.0.0 (архив GitHub Release или git-клон с тегом `v2.0.0`) и соберите в нём
   `harness-runtime` (Rust 1.100.1+):
   `cargo build --release --manifest-path native/harness-runtime/Cargo.toml`.
   Добавьте `native/harness-runtime/target/release` в `PATH`: команды ниже вызывают
   `harness-runtime` по имени. В установке 1.x нет команды `harness`: поставьте её командой
   `python3 bin/install-global.py --target-home "$HOME" --cli` или вызывайте
   `python3 <harness>/harness/bin/harness.py`.
2. Проверьте версию ledger в `.harness/orchestration/state/ledger.json`. `migrate` импортирует
   только версию 3. На версиях 1 и 2 он отказывает с кодом 2 и `protocol_unsupported`: сначала выполните
   `coordinator.py ledger migrate` установки 1.x, затем переходите к 2.0.
3. Завершите работу оркестрации. `migrate` отказывает с кодом 2 и ничего не меняет в таких случаях:
    - в QA-lane есть lease или очередь;
    - есть dispatch в состоянии `dispatched` или `working`. Дождитесь отчётов или переведите зависшие
      dispatch в `abandoned`;
    - ledger не проходит `coordinator.py ledger validate`;
    - в state-каталоге остался store прошлого отката (`AUTHORITY.json` называет `file-ledger`).
      `migrate` его не перезаписывает: архивируйте или удалите `runtime.db` и `AUTHORITY.json` сами
      и повторите команду.
4. Сохраните резервную копию каталога `.harness/orchestration/state/` вне репозитория. `migrate` сам
   делает снимок в `.harness/orchestration/state-snapshots/<utc>/`, но для аварийного отката нужна
   ещё и внешняя копия.
5. Если в `.harness/harness.lock` (поле `capabilities`) или в `.harness/integrations.json`
   (идентификаторы hooks) записано прежнее имя набора, замените его на `engineering-suite`.
   harness 2.0 другого имени этого набора не принимает, и `harness update` отказывает с
   `unknown capabilities`.

## Обновление

Обновление до 2.0.0 и перевод state на runtime store — один шаг `harness update`. Его выполняет
человек: на `ledger.json` версии 3 update запускает `harness-runtime migrate` с approval из своих
флагов.

1. Проверьте предусловия миграции без записи:

    ```bash
    harness-runtime migrate --check --repo <repo>
    ```

    Код 0 и `"ready": true` — можно обновлять. Отказ печатает код и строку `REMEDY:` с действием
    оператора; состояние не меняется. Шаг нужен только проекту с `ledger.json`: без него
    `migrate --check` отвечает кодом 2 и `nothing_to_migrate`.

2. Обновите установку и переведите state:

    ```bash
    harness update <repo> \
      --approved-by <человек> \
      --approved-at <время RFC 3339> \
      --reason <причина>
    ```

    `harness diff <repo>` заранее покажет изменения управляемых файлов. `harness update` сохраняет
    правки seed-файлов. Если изменены управляемые файлы, update печатает список дрейфа и
    останавливается до установки и до migrate: сохраните нужные правки и повторите команду с
    `--force-managed-files` и теми же тремя флагами approval. До установки первого файла update повторяет
    проверку предусловий и при отказе ничего не устанавливает. Без approval на ledger версии 3 он
    тоже ничего не устанавливает и печатает команду. Бинарник `harness-runtime` он ищет в release-сборке
    целевого репозитория, затем в release-сборке checkout harness, затем в `PATH`. Проекту без state
    оркестрации и проекту, уже переведённому на store, approval не нужен.

3. Проверьте установку:

    ```bash
    harness health <repo>
    ```

    Устраните каждый `fail` в выводе. Часто [health](commands.md#health) сам печатает команду исправления.

## Миграция state

`harness update` из раздела выше запускает эту команду сам. Отдельно её выполняют, чтобы повторить
migrate после кода 3 или 4. Команду выполняет человек. `migrate` записывает approval в audit-цепочку store и в `AUTHORITY.json`.

```bash
harness-runtime migrate --repo <repo> \
  --approved-by <человек> \
  --approved-at <время RFC 3339> \
  --reason <причина>
```

Если поле approval пустое, время не в формате RFC 3339 или время в будущем, команда отвечает кодом 2 и
`malformed_request`. На approver с префиксом `policy:` она отвечает кодом 2 и `policy_denied`.
Команда печатает одну JSON-строку. К каждому отказу она добавляет строку `REMEDY:` с действием оператора.

| Код | Значение | Что делать |
| --- | --- | --- |
| 0 | Выполнено. Повтор после точки фиксации отвечает `already_cut_over: true` и ничего не меняет | Перейдите к проверке |
| 2 | Отказ по approval или предусловию, состояние не изменено | Исправьте причину из `REMEDY:` и повторите |
| 3 | Прервано после начала, частичный store удалён, authority осталась у файлового ledger | Повторите `migrate` или вернитесь на 1.x |
| 4 | Нарушение инварианта: legacy-запись во время импорта или расхождение паритета. Authority осталась у файлового ledger | Разберите причину из `REMEDY:` вручную, затем повторите `migrate` или вернитесь на 1.x |

После кода 0:

```bash
harness health <repo>
```

## Запуск, остановка и перезапуск runtime

В Claude Code hook `runtime-autostart` запускает `serve` перед командой coordinator и
останавливает его, когда runtime больше не нужен. Подробности в разделе
[Автозапуск runtime](orchestration/operations.md#runtime-autostart). В Codex и на Windows
автозапуска нет: запустите `serve` вручную вне песочницы агента.

```bash
harness-runtime serve --repo <repo>
harness-runtime stop --repo <repo>
harness-runtime restart --repo <repo>
```

`stop` останавливает runtime так же, как SIGTERM, и до 30 с ждёт, пока освободится lock экземпляра.
`restart` выполняет `stop`, затем `serve` в том же процессе.

| Код | `stop` |
| --- | --- |
| 0 | `stopped` или `not_running`; повтор безопасен |
| 1 | Runtime не ответил или не отпустил lock за 30 с |
| 2 | Отказ, ничего не остановлено |

Если версия runtime не знает операции `shutdown`, остановите его один раз сигналом SIGTERM (на Windows
через Ctrl+Break). После этого работают `stop` и `restart`.

Полная таблица кодов и ответов находится в разделе «Остановка и перезапуск» страницы
[Rust runtime](../architecture/runtime.md).

## Откат на 1.x

Откат возвращает state-каталог установке 1.x. Его тоже выполняет человек.

1. Остановите runtime: `harness-runtime stop --repo <repo>`. Работающий `serve` держит lock
   экземпляра, и откат отказывает с кодом 2 (`lease_held`). Пока идёт откат, не запускайте
   команды coordinator: в Claude Code автозапуск снова поднимет `serve`.
2. Дождитесь, пока QA-lane опустеет и исполнения завершатся. Откат отказывает с кодом 2, если в QA-lane
   есть lease или очередь или если исполнение dispatch находится в `launching`, `running`, `stopping`
   или `unknown`. Dispatch в `dispatched` или `working` с остановленным исполнением экспортируется
   как есть.
3. Выполните откат:

    ```bash
    harness-runtime rollback --to-legacy --repo <repo> \
      --approved-by <человек> \
      --approved-at <время RFC 3339> \
      --reason <причина>
    ```

    Коды выхода те же, что у `migrate`. Повтор после завершения отвечает
    `already_rolled_back: true` с кодом 0. Повтор после сбоя продолжает с последнего завершённого
    шага.

4. Верните проект на последний релиз 1.x, `v1.5.1`. В checkout harness переключитесь на тег
   `v1.5.1` (или распакуйте архив этого релиза из GitHub Releases) и выполните из него
   `python3 harness/bin/harness.py update <repo>`.
5. Проверьте state командой `coordinator.py ledger validate` установки 1.x. Если проверка прошла,
   откат завершён. Если нет, остаётся только аварийный откат снимком (ниже).

Что остаётся после отката:

- `ledger.json` снова имеет `version: 3`, а `AUTHORITY.json` содержит `authority: file-ledger`.
- Архив `state/runtime-export/<store_id>.tar` хранит audit-цепочку, operations и состояние QA-lane.
  Его sha256 записан в audit-записи `runtime-rollback` и в `AUTHORITY.json`.
- `runtime.db` остаётся read-only для разбора, версия его схемы не понижается.

## Аварийный откат снимком

Если `rollback --to-legacy` недоступен или `ledger validate` 1.x не принимает его результат,
state-каталог возвращают из резервной копии или из снимка `state-snapshots/<utc>/`, который сделал
`migrate`. Команды для такого отката нет. Его выполняют вручную и только с отдельного одобрения
владельца проекта, потому что он теряет всё, что runtime записал после cutover:

- batch, dispatch, отчёты, решения и approvals, созданные после миграции;
- audit-записи store, включая запись cutover;
- состояние QA-lane и исполнений.

Порядок:

1. Получите одобрение владельца и запишите его вместе с причиной там, где проект хранит решения.
2. Остановите runtime: `harness-runtime stop --repo <repo>`.
3. Перенесите текущий `.harness/orchestration/state/` в архив вне репозитория. `runtime.db` в нём не
   удаляйте: он остаётся единственной копией записей после cutover.
4. Скопируйте содержимое снимка или резервной копии на место `.harness/orchestration/state/`.
5. Верните проект на `v1.5.1` и выполните `coordinator.py ledger validate`, как в шагах 4 и 5
   обычного отката.

## Смотрите также {#see-also}

- [Обновление Harness](update.md): обычный порядок обновления внутри 2.x.
- [Включение и конфигурация оркестрации](orchestration/setup.md): запуск runtime, сервис `systemd` и проверка настроек.
- [Rust runtime](../architecture/runtime.md): как устроен процесс и какие коды он возвращает.
- [Восстановление](orchestration/recovery.md): команды `recovery` для остановленного batch.
- [Troubleshooting](troubleshooting.md): сообщения CLI, hooks и runtime.
- [Платформы](../project/platforms.md): что проверяет CI на каждой платформе.
