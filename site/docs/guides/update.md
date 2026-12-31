# Обновление Harness

Обновление идёт по порядку: новая версия кода harness, просмотр изменений, запись в проект, проверка и
runtime. Только третий шаг, `update`, меняет проект. До него всё можно посмотреть без последствий.

```bash {.ah-code-wrap}
harness self-update
harness diff /path/to/repository
harness update /path/to/repository
harness health /path/to/repository
```

Если команда `harness` [не установлена](../getting-started/index.md#harness), вызывайте
`python3 harness/bin/harness.py` из клона harness.

!!! warning "Переход с 1.x"

    На проекте с `ledger.json` версии 3 `harness update` с флагами approval переводит состояние
    оркестрации на runtime store. Эту команду запускает только человек, порядок описан в
    [руководстве по миграции на 2.0](upgrade-2-0.md).

## 1. Обновите клон harness: self-update {#self-update}

Проект получает файлы той версии harness, из которой запущена команда. Поэтому сначала обновите клон:

```bash {.ah-code-wrap}
harness self-update                 # ветка origin/HEAD
harness self-update --ref <ветка>   # другая ветка origin
```

`harness self-update` получает ветку из `origin` и переводит клон на её последний коммит в
detached HEAD. Команда отказывает и клон не трогает, если:

- в клоне есть незакоммиченные правки или коммиты, которых нет в `origin`;
- ветки нет в `origin`;
- CLI лежит внутри другого репозитория.

Держите для этого отдельный клон, в котором не ведётся разработка: `self-update` меняет его HEAD.

## 2. Посмотрите изменения: diff {#diff}

```bash {.ah-code-wrap}
harness diff /path/to/repository
```

Команда ничего не записывает. Код `0` означает, что snapshot совпадает с версией harness, код `1` — что
есть расхождения. `--json` печатает машиночитаемый отчёт.

| Группа | Что произошло с файлом | Что сделает `update` |
| --- | --- | --- |
| `added`, `missing` | Появился в новой версии или удалён в проекте | Запишет |
| `package_changed` | Изменился только в harness | Заменит |
| `retired` | Больше не входит в состав, вы его не меняли | Удалит |
| `local_changed` | Изменён только в проекте | Остановится |
| `conflict` | Изменён и в проекте, и в harness | Остановится |

Строки `seed_differing` относятся к seed-файлам: [hooks](../concepts/hooks.md), правилам, субагентам и
инструкциям, которые проект может править сам. Из-за них `update` не останавливается.

## 3. Обновите проект: update {#update}

Закоммитьте или сохраните свои правки, затем выполните:

```bash {.ah-code-wrap}
harness update /path/to/repository
```

Если управляемые файлы изменены локально, команда печатает их список, завершается ошибкой и ничего не
меняет. Решите, что делать с правками, и при необходимости повторите с флагом:

| Флаг | Что перезаписывает | Резервная копия |
| --- | --- | --- |
| без флага | Неизменённые управляемые файлы и seed-файлы, устаревшие по версии | для seed-файлов |
| `--force-managed-files` | Все управляемые файлы; изменённые seed-файлы остаются | нет |
| `--force-seed-file PATH` | Один seed-файл; флаг можно повторять | да |
| `--force-seed-files` | Все отличающиеся seed-файлы | да |
| `--force` | Управляемые и seed-файлы | только для seed-файлов |

Копии seed-файлов лежат в `.harness/.sandboxes/seed-backups/<UTC-время>/`. [Контракт слияния](../hooks/install-and-update.md)
описывает, как `update` сливает настройки hooks и делит seed-файлы на группы.

`--capability` задаёт весь состав заново, например при включении
[оркестрации](orchestration/setup.md#1). Повторите флаг для каждой capability, которую нужно сохранить:
файлы остальных `update` удалит. Без флага состав остаётся прежним.

### Обновление из песочницы агента {#sandbox}

Песочница агента не даёт записывать в `.claude/hooks`, `.claude/settings*.json` и каталог skills,
поэтому `harness update` из агента падает с `Read-only file system`. Исключение по имени команды не
зависит от пути к клону. Добавьте в `sandbox.excludedCommands` в `~/.claude/settings.json`:

```json
["harness update *", "harness health *", "harness self-update *"]
```

Исключённая команда по-прежнему проходит проверку разрешений runtime. Запись в `.claude/` может
потребовать подтверждения.

## 4. Проверьте установку: health {#health}

```bash {.ah-code-wrap}
harness health /path/to/repository
```

При `fail` команда печатает причину и команду исправления. Как читать отчёт, описано в
[«Полезных командах»](commands.md#health), а частые сообщения разобраны в
[Troubleshooting](troubleshooting.md).

Codex запускает hooks проекта только после подтверждения. Если `update` изменил `.codex/hooks.json`,
подтвердите их заново. Остальные ИИ должны доверять каталогу проекта. Строка
`ещё ни разу не запускались` в `harness health` называет ИИ, у которых hooks пока не работали
([подробнее](../hooks/install-and-update.md#hooks-activity)).

## 5. Обновите runtime {#runtime}

Шаг нужен только с `backend-orchestration`. `harness update` не обновляет бинарник `harness-runtime`,
поэтому пересоберите его в клоне harness:

```bash {.ah-code-wrap}
cd ~/.local/share/agent-harness/native/harness-runtime
cargo build --release
```

Если в `PATH` лежит копия бинарника, замените и её. `harness health` об устаревшей копии не
предупредит: проверка `orchestration.runtime_build` сравнивает сборку с исходниками, только когда они
лежат в самом проверяемом репозитории.

Работающий `serve` продолжает выполнять прежний код, поэтому после сборки перезапустите его:

```bash {.ah-code-wrap}
harness-runtime restart --repo /path/to/repository
```

Сервис `systemd` перезапускайте через него самого:
`systemctl --user restart harness-runtime.service`.

Запуск, сервис `systemd` и автозапуск описаны в разделе [Runtime](orchestration/setup.md#runtime).

## Смотрите также {#see-also}

- [Релизы](../releases/index.md): что изменилось в каждой версии harness.
- [Миграция на 2.0](upgrade-2-0.md): переход с 1.x, перенос состояния оркестрации и откат.
- [Установка и обновление hooks](../hooks/install-and-update.md): как `update` сливает настройки hooks и что с seed-файлами.
- [Настройка проекта в консоли](../console-configuration.md): то же обновление с просмотром diff каждого файла.
- [CLI и конфигурация](../reference/cli.md): флаги `self-update`, `diff`, `update` и `health`.
- [Troubleshooting](troubleshooting.md): сообщения установщика и что с ними делать.
