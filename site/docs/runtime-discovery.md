# Обнаружение skills и профили

Каждый runtime находит скиллы проекта по ссылкам на `.harness/skills/`, где лежит установленный
набор. Эта страница объясняет, какие ссылки читает runtime, как сузить набор профилем и какие скиллы
видят субагент, внешний worker и отдельный worktree. [Hooks](hooks/index.md) подключаются отдельно,
через файлы настроек runtime.

| Runtime | Проектный путь | Глобальные `start-project` и `integrate-project` |
| --- | --- | --- |
| Claude Code | `.claude/skills` → `.harness/skills` | `~/.claude/skills/start-project`, `~/.claude/skills/integrate-project` |
| Codex | `.agents/skills` → `.harness/skills` | `~/.agents/skills/start-project`, `~/.agents/skills/integrate-project` |
| Gemini CLI | `.agents/skills` → `.harness/skills` (без создания `.gemini/skills`) | `~/.agents/skills/start-project`, `~/.agents/skills/integrate-project` (`~/.gemini/GEMINI.md`) |

`harness init`, `adopt` и `update` создают или проверяют проектные ссылки и записывают
`.harness/skills/REGISTRY.md` с именами, путями и описаниями установленного набора.
`harness health` проверяет целостность файлов и ссылок. `bin/install-global.py` создаёт
глобальный профиль и ссылки на `global-skills/start-project` и `global-skills/integrate-project`
для выбранного runtime.

Runtime не загружает полный текст скилла в каждую сессию. Он выбирает скилл по метаданным
и только потом читает его `SKILL.md`. Закреплённые upstream-файлы хранятся побайтно, поэтому
их frontmatter и настройки вызова остаются такими же, как в исходном скилле. Интеграции, которыми
владеет проект, записаны в `.harness/integrations.json`: путь, SHA-256, runtime-цель и проверка
активации. Значения секретов там не хранятся.

Правила проекта из `.claude/rules/` runtime получают по-разному. Claude Code загружает их
автоматически. Codex и Gemini CLI этот каталог не читают и правил по путям не поддерживают:
`AGENTS.md` (для Codex) и `GEMINI.md` (для Gemini CLI, с `@AGENTS.md`) требуют в начале каждой
сессии прочитать каждый файл `.claude/rules/`. Это явное чтение по указателю, а не автоматическая
загрузка или enforcement.

Hooks проекта подключаются не через ссылки на `.harness/skills/`. `harness init`, `adopt` и `update`
дописывают управляемые записи в `.claude/settings.local.json` для Claude Code, в `.codex/hooks.json`
для Codex, в `.gemini/settings.json` для Gemini CLI, в `.agents/hooks.json` для Antigravity, в
`.grok/hooks/agent-harness.json` для терминала `grok` и в `.cursor/hooks.json` для приложения Grok Build,
которое раньше называлось Cursor. Записи пользователя они не трогают. Каждая запись вызывает одну и ту же
команду `guard.sh`, поэтому команды, правки файлов и вызовы MCP во всех ИИ проверяет одна таблица правил.

ИИ запускает hooks проекта только после доверия:

- Codex — слою `.codex/` и каждой записи по хэшу;
- Gemini CLI — каталогу проекта в `~/.gemini/trustedFolders.json` со статусом `TRUST_FOLDER`;
- Antigravity и приложение Grok Build — каталогу проекта;
- `grok` — каталогу проекта: команда `/hooks-trust` или запуск с `--trust`.

Проверка `hooks.policy` в `harness health` показывает подключённые и отсутствующие hooks каждого ИИ, а
`hooks.activity` — отвечают ли они и в каких ИИ ещё ни разу не запускались.
Подробности: [install-and-update](hooks/install-and-update.md).

Antigravity и Cursor тоже ищут скиллы в `.agents/skills`. Сужение набора профилем подтверждено для
Codex, Gemini CLI и Antigravity. Для Claude Code оно не гарантировано: в linked worktree без ссылки
`.claude/skills` он находит полный набор main checkout. Для Cursor это не проверено. Текущий статус
показывает `harness runtime-events . --list-adapters` в поле `profile_isolation`.

## Профили скиллов {#_1}

[Профиль скиллов](getting-started/settings/skill-profiles.md) сужает набор, который runtime видит
в main checkout, без удаления скиллов из `.harness/skills/`. Профили описывает необязательный файл `.harness/skill-profiles.json`; рядом
`harness init`, `adopt` и `update` ставят его JSON Schema `.harness/skill-profiles.schema.json`.

Те же команды собирают профили одной функцией: для каждого профиля создают каталог
`.harness/skill-profiles/<профиль>/` со ссылками на скиллы из `.harness/skills/` и собственным
`REGISTRY.md`, а результат resolver записывают в `.harness/skill-profiles.lock.json`. Если в файле
задан `interactive`, ссылки `.claude/skills` и `.agents/skills` ведут на
`.harness/skill-profiles/<interactive>`; без `interactive` и без файла профилей они ведут на
`.harness/skills`, как раньше. Некорректный файл останавливает команду с кодом 2 до первой записи,
поэтому уже собранные каталоги не меняются.

Ссылку обнаружения, которую поставил harness, `update` переключает без `--force`. Чужую ссылку или
каталог на её месте команда не заменяет и называет путь. Проверка `files.skill_profiles` в
`harness health` сообщает `warn`, когда каталоги профилей или resolved-файл расходятся с
конфигурацией, а `harness health --fix` пересобирает их той же функцией, что и `harness update`.
Профиль не ограничивает доступ: скилл вне профиля остаётся в `.harness/skills/`, и
`files.skill_snapshot` не считает суженный набор расхождением. `harness uninstall` удаляет каталоги
профилей, resolved-файл и схему; `.harness/skill-profiles.json` сохраняется в резервной копии.

### Субагенты и in-process роли

Субагент Claude Code наследует список скиллов родительской сессии: в его первом запросе те же
инструмент `Skill` и описания скиллов, что и у родителя. Это проверено на Claude Code 2.1.332.
Поэтому субагенту нельзя задать собственный профиль: `harness update` не пишет поле
`skills` во frontmatter `.claude/agents/*.md`, и субагент видит набор сессии, которая его запустила,
включая скиллы вне проекта.

В Claude Code роль оркестрации с `transport: in-process` работает как субагент coordinator-сессии
в main checkout. Поэтому она видит профиль `interactive`, а без него — весь `.harness/skills/`.
Профили `worker.roles` и `worker.default` из `.harness/skill-profiles.json` её набор не сужают, хотя
`dispatch create` закрепляет снимок профиля роли в brief. Эти профили рассчитаны на внешний worker
с `transport: external`: его набор строит adapter worker-а из снимка brief (подраздел «Внешний
worker»). Профиль и здесь не ограничивает доступ: субагент может прочитать любой `SKILL.md` по пути.

### Внешний worker

Внешний worker с `transport: external` получает профиль своей роли из brief: `dispatch create`
закрепляет в нём снимок `skill_profile` с SHA-256 каждого `SKILL.md`. Перед запуском adapter worker-а
(`claude_worker.py`, `codex_worker.py`, `gemini_worker.py` или `antigravity_worker.py`) сверяет
SHA-256 `SKILL.md` в main checkout со снимком.
Если скилл изменился после approval, adapter отказывает в запуске и советует заново предложить
dispatch (`coordinator.py dispatch propose`), поэтому worker не получает набор, который человек не
одобрял.

Затем adapter строит каталог сессии `.harness/.sandboxes/skill-sessions/<dispatch>/` со ссылками на
скиллы профиля в `<main>/.harness/skills/` и записывает в его `state.json` исходное состояние ссылок
`.claude/skills` и `.agents/skills` issue worktree. Отслеживаемой ссылке adapter ставит флаг
`skip-worktree` и направляет её на каталог сессии, а отсутствующую ссылку создаёт: без ссылки в
linked worktree Claude Code находит набор main checkout через Git. Поэтому
`git status` worktree остаётся чистым, а переключённые ссылки не попадают в `changed_files`. Ссылку,
которую Git не отслеживает и не игнорирует, adapter не создаёт: он отказывает в запуске и советует
добавить путь в `.gitignore`.

После выхода worker-а adapter возвращает ссылкам исходные цели и флаги и удаляет каталог сессии.
То же происходит, когда runtime останавливает worker сигналом SIGTERM, например по дедлайну.
Если adapter убит или упал, ссылки по `state.json` восстанавливают
`dispatch cancel --runtime-stopped` и recovery (`batch resume-stop`, `batch rewind`).
`dispatch publish` отказывает, если хотя бы один коммит batch меняет `.claude/skills`,
`.agents/skills` или `.gemini/skills`, и советует восстановить ссылку и пересобрать коммит. Если
проект создал `.gemini/skills` вручную, adapter так же переключает и восстанавливает её
в worktree (не создавая при отсутствии).

В двух случаях adapter профиль не применяет: worker видит весь набор, а причина выводится в stderr.
Brief с `rebase_target_commit` (rebaser и developer-retry по маршруту `rebase-fix-forward`)
запускается без профиля, потому что при выставленном `skip-worktree` rebase останавливается, если
целевая ветка меняет ссылки. Контейнерный исполнитель (`HARNESS_EXECUTOR=docker`) тоже работает без
профиля: ссылки сессии указывают на пути хоста, которых в контейнере может не быть. Профиль не
ограничивает доступ: worker может прочитать любой `SKILL.md` по пути.

## Профиль ресурсов в worktree {#worktree-profiles}

Профиль нужен, когда в одной ветке агенту хватает части скиллов, правил и агентов. Есть две команды,
и вместе они не работают:

| Команда | Что меняет | Как вернуть полный набор |
| --- | --- | --- |
| `harness worktree-skills <repo> <worktree>` | даёт worktree тот же профиль скиллов `interactive`, что и main checkout | `--clear` |
| `harness worktree-profile <repo> <worktree> --profile <имя>` | даёт worktree скиллы, rules и agents профиля из `.harness/flows.json` | `--reset` |

```bash
harness worktree-profile . .harness/.sandboxes/worktrees/issue-101 --profile docs
harness worktree-profile . .harness/.sandboxes/worktrees/issue-101 --reset
harness worktree-profile . .harness/.sandboxes/worktrees/issue-101 --recover
```

Без команды worktree видит полный набор. Исключение — [собственный flow](guides/custom-flows.md): перед
запуском worker-а coordinator сам применяет профиль, закреплённый за этапом, а если у этапа профиля нет,
снимает прежний. Если переключение прервалось, выполните `--recover`. До этого worker в worktree не
запускается. Повреждённый профиль показывает проверка `files.worktree_profile`; запускайте
`harness health` на самом worktree.

Профиль экономит контекст, но не ограничивает доступ: агент по-прежнему может прочитать любой файл
проекта. Правила ссылок, отказы и совместимость описаны в разделе
[«Профиль ресурсов в worktree»](agents/worktrees.md#worktree-resource-profile) инструкции о worktree.

## Снимки ресурсов {#resource-snapshots}

`worktree-profile` ведёт ссылки не на исходные файлы, а на их неизменяемую копию в
`.harness/.sandboxes/resource-snapshots/<id>/`. Поэтому правка скилла не меняет то, что видит агент,
пока вы не примените профиль заново. Перед запуском worker adapter сверяет снимок: если файл изменён
или пропал, запуск останавливается. Повторный `--profile` восстанавливает снимок.

```bash
harness resource-snapshots .
harness resource-snapshots . --prune
```

Первая команда показывает каждый снимок, его состояние (`ok`, `corrupted` или `missing`) и то, что
его удерживает: worktree (`worktree:<имя>`) или batch с flow (`run:<имя>`). Вторая удаляет только
снимки, которые ничто не удерживает. `harness cleanup` снимки не трогает.

## Смотрите также {#see-also}

- [Профили скиллов](getting-started/settings/skill-profiles.md): поля `.harness/skill-profiles.json` и примеры.
- [Flow: обзор и устройство](guides/custom-flows.md): как описать ресурсы и профили в `.harness/flows.json`.
- [Роли и транспорт](getting-started/settings/orchestration/roles.md): чем внешний worker отличается от in-process роли.
- [Worktree](agents/worktrees.md): как создать worktree и подготовить его окружение.
- [CLI](reference/cli.md): полный список флагов и кодов отказа.
- [Установка и обновление hooks](hooks/install-and-update.md): как подключить hooks к каждому ИИ.
