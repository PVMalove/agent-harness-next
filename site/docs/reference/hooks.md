# Политика и профили hooks {#hooks}

Здесь собран контракт hooks: ключ политики, что меняет каждый профиль, коды причин отказа, разовое
разрешение и журнал решений. Зачем нужны hooks и как они устроены, объясняет страница
[«Hooks и профили»](../concepts/hooks.md). События, вход и выход каждого hook описаны в
[карте hooks](../hooks/index.md).

## Ключ hook_policy {#hook-policy}

Профиль задают только в файле `.harness/project.json`. Переменные окружения и параметры инструментов на
него не влияют.

```json
{
  "hook_policy": {
    "profile": "standard",
    "escalations": [
      {"profile": "strict", "paths": ["migrations/**"]},
      {"profile": "strict", "roles": ["review", "qa"]}
    ]
  }
}
```

- **Профиль** — `minimal`, `standard` или `strict`. Без ключа действует `standard`. Если файл или ключ
  нельзя прочитать, hooks применяют `strict`.
- **Эскалация** повышает профиль для путей, ролей или их сочетания. Эскалацию слабее базового профиля
  `harness health` отвергает.
- **Где действует эскалация.** Coordinator проверяет её условия и применяет профиль к нужным путям и
  ролям. Hook не знает роль и пути команды, поэтому берёт самый строгий профиль из базового и всех
  эскалаций.

Все поля и ограничения перечислены в [настройках проекта](../getting-started/settings/project.md).

## Профили {#profiles}

| Поведение | `minimal` | `standard` | `strict` |
| --- | --- | --- | --- |
| Критические guards | да | да | да |
| Полный прогон проверок без ограничения вывода: [require-bounded-check](../hooks/require-bounded-check.md) | предупреждение | блокирует | блокирует |
| Первое касание рискованного пути: [impact-first-touch](../hooks/impact-first-touch.md) | нет | предупреждение | предупреждение |
| Неотчитанные точечные проверки: [targeted-check-reminder](../hooks/targeted-check-reminder.md) | нет | предупреждение | предупреждение |
| Проверка файла сразу после правки: [check-edited-file](../hooks/check-edited-file.md) | нет | предупреждение | предупреждение |
| Каждая правка чувствительного пути: [sensitive-path-recheck](../hooks/sensitive-path-recheck.md) | нет | нет | предупреждение |
| Граница высокого риска в coordinator | нет | нет | отказ |

**Граница высокого риска** работает не в hook, а в coordinator. Под `strict` он отказывает с ошибкой
`strict_impact_unknown`, если изменение задевает чувствительный путь, а его влияние не доказано планом
проверок. Так защищены запуск ревью и QA, `qa run` и публикация. Условия разобраны на странице
[ядра hooks](../hooks/hook-response.md).

<span id="guards"></span>
<span id="hooks_1"></span>

## Критические guards и коды причин {#rules}

Критические guards блокируют в любом профиле, включая `minimal`. Отказ всегда называет код причины. От
кода зависит, может ли человек разрешить действие один раз:

| Hook | Причины, которые снимает человек | Окончательный отказ |
| --- | --- | --- |
| [block-direct-master](../hooks/block-direct-master.md) | — | `direct-commit`, `direct-commit-unresolved` |
| [block-pr-merge](../hooks/block-pr-merge.md) | — | `pr-merge` |
| [protect-hook-policy](../hooks/protect-hook-policy.md) | `mcp-config-edit` | `agent-config-edit`, `hook-policy-changed`, `hook-policy-protected`, `hook-policy-unparseable`, `self-approval`, `apply-patch-unparseable` |
| [protect-secrets](../hooks/protect-secrets.md) | `secret-access`, `secret-in-commit` | `secret-leak` |
| [protect-files](../hooks/protect-files.md) | `outside-workspace`, `project-loss` | — |
| [block-dangerous-commands](../hooks/block-dangerous-commands.md) | `system-change`, `remote-code`, `publication`, `infrastructure-change`, `data-loss`, `unrestricted-agent` | — |
| [block-dangerous-git](../hooks/block-dangerous-git.md) | `dangerous-git`, `branch-force-delete` | — |
| [require-qa-gate](../hooks/require-qa-gate.md) | `qa-gate-missing` | — |
| [block-public-attribution](../hooks/block-public-attribution.md) | `public-attribution`, `public-metadata-file-unreadable` | — |
| [check-branch-name](../hooks/check-branch-name.md) | `branch-name` | — |
| [check-worktree-branch-name](../hooks/check-worktree-branch-name.md) | `worktree-branch-name` | — |
| [block-scratch-outside-docs-tasks](../hooks/block-scratch-outside-docs-tasks.md) | `scratch-location`, `pr-body-location` | `apply-patch-unparseable` |

- Сбой любого критического guard даёт окончательный отказ `internal-error`.
- Причину `hook-policy-changed` hook называет после команды, которая уже изменила защищённый файл. Claude
  Code перед следующей командой один раз спрашивает человека, знает ли он об этом изменении; остальные ИИ
  получают один отказ.
- `require-bounded-check` не критический: в `standard` и `strict` он блокирует с причинами
  `unbounded-check` и `hook-check-crashed`, и обе снимает человек.
- `check-worktree-branch-name` работает только в Claude Code: у остальных ИИ нет такого инструмента.
- Субагента test-author ограничивает отдельный [test-author-guard](../hooks/test-author-guard.md). Он
  разрешает писать только в тестовую зону и запускать один выбранный тест. Файл guard копирует установка,
  а подключает его описание агента, поэтому профиль на него не влияет.

## Разовое разрешение: harness allow {#allow}

```bash {.ah-code-wrap}
harness allow <код>
```

Код запроса, например `bxyt-q5av`, приходит в ответе hook. Других аргументов у команды нет. Она показывает
ИИ, каталог, инструмент, действие без секретов и причину, а затем спрашивает «Разрешить один раз? да/нет».
Ответ «нет» тоже записывается.

| Что | Сколько действует |
| --- | --- |
| Запрос | сутки: столько его можно разрешить или отклонить |
| Ответ человека | 10 минут, один раз, для того же действия в той же сессии и том же каталоге |
| Разрешённая команда | до конца команды или до следующей команды этого ИИ, но не дольше часа |
| Ожидание ответа worker-ом | до 5 минут; если человек не ответил, следующие отказы не ждут |

Команде нужен терминал человека: процесс, который запустил ИИ, получит отказ. В контейнере разрешить
действие нельзя. Разрешение распространяется на всю команду, поэтому [обёртки](../hooks/call-guard.md) и
Git-hooks внутри неё второй раз не спрашивают.

Самого человека Git-hooks спрашивают в терминале `[y/N]`. Согласие действует 10 минут, а без терминала
Git останавливает команду.

## Журнал решений {#decision-journal}

Каждое решение hook, обёртки и Git-hook записано строкой в файл
`.harness/.sandboxes/logs/hook-decisions.jsonl` основного checkout: время, ИИ, событие, инструмент,
сессия и решение. У остановленного действия и у замечания названы ещё правило, причина, начало действия
без секретов и ответ человека. Поэтому по журналу видно, что hooks остановили и кто это разрешил.
Запрос человека в журнал не попадает, а менять журнал агент не может. Файл больше 4 МБ становится
`hook-decisions.jsonl.1`, и запись продолжается в новый.

## Проверка в harness health {#health}

| Проверка | Что показывает |
| --- | --- |
| `hooks.policy` | Профиль и его источник, файлы hooks, подключение критических guards у каждого ИИ, отличия от шаблона |
| `hooks.activity` | Отвечают ли hooks на пробные команды, сколько действий они остановили за 7 дней по журналу, какой ИИ ещё ни разу их не запускал |
| `harness health . --hook <hook_id>` | Один hook: исходный и установленный файл, события каждого ИИ и последнее решение |

Как читать результат и чем исправлять ошибки, описано на странице
[установки и обновления hooks](../hooks/install-and-update.md#hooks-activity).

## Политика и аудит {#audit}

При approval coordinator закрепляет digest политики hooks в brief. Поэтому смена профиля видна как
изменение контракта: если проверенный план описывает одну политику, а исполнение идёт при другой, это
заметно до публикации.

Профиль меняет человек, когда правит конфигурацию проекта. Агент не может изменить ни настройки
hooks, ни ключ политики: это блокируется во всех профилях. Команды
[восстановления](../guides/orchestration/recovery.md) (`ledger lock-status`, `qa clear-stale-lease`,
`batch rewind`, `dispatch cancel`) не блокирует ни один профиль, иначе из отказа не было бы выхода.

## Смотрите также {#see-also}

- [project.json](../getting-started/settings/project.md): поля `hook_policy` и другие настройки, от которых зависят hooks.
- [Карта hooks](../hooks/index.md): события и назначение каждого hook.
- [Установка и обновление hooks](../hooks/install-and-update.md): файлы настроек каждого ИИ, Git-hooks и проверки `health`.
- [Полезные команды](../guides/commands.md): когда выполнять `harness allow` и `harness health`.
- [CLI](cli.md): остальные команды `harness`.
- [Диагностика](../guides/troubleshooting.md): разбор частых отказов.
