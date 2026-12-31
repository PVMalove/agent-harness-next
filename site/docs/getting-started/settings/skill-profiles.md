# Профили скиллов

`.harness/skill-profiles.json` — необязательный файл с именованными наборами скиллов. Профиль
задаёт, какие скиллы видит runtime в main checkout и в worktree пользователя, а какие — внешний
worker каждой роли оркестрации. В том же файле задают бюджет стартового контекста. Без файла
runtime видит весь `.harness/skills/`, как раньше.

Профиль сужает список скиллов, который runtime показывает модели, но не ограничивает доступ:
скилл вне профиля остаётся в `.harness/skills/`, и агент может прочитать любой `SKILL.md` по пути.

## Кто создаёт и читает файл {#owners}

Установщик файл не создаёт: его пишет проект, вручную или по шагу «Профили скиллов» скилла
[`/start-project`](../../skills/start-project.md). Рядом с ним `harness init`, `adopt` и `update`
ставят схему `.harness/skill-profiles.schema.json`; в самом файле укажите
`"$schema": "./skill-profiles.schema.json"`, чтобы редактор подсказывал поля.

| Кто | Что делает с файлом |
| --- | --- |
| `harness init`, `adopt`, `update` | Проверяют файл и собирают профили: каталоги `.harness/skill-profiles/<профиль>/`, resolved-файл `.harness/skill-profiles.lock.json` и ссылки `.claude/skills` и `.agents/skills` на профиль `interactive`. Ошибка в файле останавливает команду с кодом 2 до первой записи. |
| `harness health` | `files.skill_profiles` сверяет файл со скиллами, ролями и собранными каталогами; `files.context_budget` сравнивает оценку стартового контекста с бюджетом. `harness health --fix` пересобирает каталоги профилей. |
| `harness context-budget` | Показывает оценку стартового контекста для полного набора и каждого профиля, ничего не пишет. |
| `harness worktree-skills` | Направляет ссылки worktree пользователя на профиль `interactive` main checkout. |
| `dispatch create` | С `backend-orchestration` закрепляет в brief снимок профиля роли из resolved-файла. |
| `harness uninstall` | Удаляет каталоги профилей, resolved-файл и схему; `.harness/skill-profiles.json` сохраняется в резервной копии. |

Как профили попадают в runtime, описывает страница
[«Обнаружение runtime»](../../runtime-discovery.md), команды — [справочник CLI](../../reference/cli.md#context-budget).

## Поля {#fields}

На верхнем уровне лежит объект. Имена профилей, скиллов и ролей подчиняются шаблону
`^[a-z0-9][a-z0-9_-]*$`. Ключи вне таблицы запрещены на каждом уровне.

| Поле | Правило проверки |
| --- | --- |
| `$schema` | Необязательная строка: путь к схеме. |
| `profiles` | Объект «имя профиля → профиль». |
| `profiles.<профиль>.skills` | Обязательный непустой массив уникальных имён скиллов. Каждый скилл должен быть установлен в `.harness/skills/`. |
| `profiles.<профиль>.ignore_mentions` | Необязательный массив уникальных имён скиллов: упоминания `/<скилл>`, о которых не нужно предупреждать (см. [«Зависимости скиллов»](#dependencies)). |
| `interactive` | Имя профиля из `profiles`: набор main checkout и worktree пользователя. Без поля ссылки ведут на весь `.harness/skills/`. |
| `worker.default` | Имя профиля из `profiles` для роли без собственной записи в `worker.roles`. |
| `worker.roles` | Объект «роль → имя профиля из `profiles`». Роль должна быть установлена в `.harness/orchestration/roles/`. |
| `budget.total_tokens` | Целое ≥ 1: порог для полного набора скиллов и для каждого профиля без собственного порога. |
| `budget.profiles` | Объект «имя профиля из `profiles` → целое ≥ 1»: порог отдельного профиля. |
| `context_window_tokens` | Целое ≥ 1: размер окна модели; `harness context-budget` показывает долю окна. |

Раздел `worker` действует только с capability `backend-orchestration`. Без неё он не применяется,
и проверка даёт предупреждение `worker section does not apply`.

## Зависимости скиллов {#dependencies}

Resolver просматривает все файлы каждого скилла профиля и ищет ссылки на другие установленные
скиллы:

- **Жёсткая ссылка** `../<скилл>/` — скилл читает файлы другого скилла. Если этого скилла нет в
  профиле, файл некорректен: `harness update` завершается с кодом 2, а `files.skill_profiles`
  даёт `fail`.
- **Мягкое упоминание** `/<скилл>` — скилл советует вызвать другой скилл. Если его нет в профиле,
  проверка даёт `warn`. Добавьте скилл в профиль или перечислите его в `ignore_mentions`, если
  совет в этом профиле не нужен.

## Профиль роли {#role-profile}

Внешний worker роли получает профиль `worker.roles[<роль>]`, а если записи нет — `worker.default`.
Без обоих полей brief не содержит снимка профиля, и worker запускается без профиля, как раньше.

`dispatch create` закрепляет в brief снимок профиля с SHA-256 каждого `SKILL.md`, а approval
привязан к его digest. Изменение файла профилей после approval не меняет уже созданный dispatch;
если скилл изменился, adapter worker-а отказывает в запуске. Устаревший resolved-файл
останавливает `dispatch create` до `harness health --fix`.

Профиль роли действует только для внешнего worker-а (`transport: external`). Роль с
`transport: in-process` и субагенты Claude Code видят набор родительской сессии, то есть профиль
`interactive`. Worker с целью rebase и контейнерный исполнитель работают без профиля. Подробности —
в разделах [«Субагенты и in-process роли»](../../runtime-discovery.md)
и [«Внешний worker»](../../runtime-discovery.md).

## Бюджет стартового контекста {#budget}

`harness context-budget` оценивает стартовый контекст Claude Code и Codex по источникам проекта:
файлу инструкций, правилам, метаданным скиллов и описаниям агентов. Оценка строится для полного
набора скиллов и для каждого профиля `interactive`, `worker.default` и `worker.roles`.

Порог полного набора — `budget.total_tokens`. Порог профиля — `budget.profiles.<профиль>`, а если
его нет — `budget.total_tokens`. Проверка `files.context_budget` никогда не даёт `fail`:

- бюджет не задан — `ok` с итогами;
- все итоги в пределах порогов — `ok`;
- порог превышен — `warn` с итогом, порогом и тремя крупнейшими источниками;
- файл профилей некорректен — `warn` без сравнения, причину показывает `files.skill_profiles`.

Оценка — верхняя граница по калиброванному оценщику, а не биллинг провайдера. MCP не измеряется,
глобальный профиль пользователя (`~/.claude/CLAUDE.md`, `~/.claude/skills`, `~/.agents/skills`) в
итог не входит.

## Пример {#example}

```json
{
  "$schema": "./skill-profiles.schema.json",
  "profiles": {
    "core": {
      "skills": ["qa-gate", "code-review", "tdd"],
      "ignore_mentions": ["implement", "fast-implement", "diagnosing-bugs"]
    },
    "developer": {
      "skills": ["tdd", "qa-gate", "diagnosing-bugs"],
      "ignore_mentions": ["implement", "fast-implement", "improve-codebase-architecture", "setup-labels"]
    }
  },
  "interactive": "core",
  "worker": {
    "default": "core",
    "roles": {
      "developer": "developer"
    }
  },
  "budget": {
    "total_tokens": 40000,
    "profiles": {
      "core": 15000
    }
  },
  "context_window_tokens": 200000
}
```

Main checkout видит три скилла профиля `core`. Внешний worker роли `developer` получает профиль
`developer`, остальные роли — `core`. Полный набор и профиль `developer` сравниваются с порогом
40000, профиль `core` — с порогом 15000. Список `ignore_mentions` зависит от установленных
скиллов: проверьте его своим `harness health`.

## Проверка и исправление ошибок {#check}

После правки файла выполните из каталога проекта:

```bash {.ah-code-wrap}
harness update .
harness health .
harness context-budget .
```

| Диагностика | Что сделать |
| --- | --- |
| `invalid .harness/skill-profiles.json` (код 2 у `update`) или `fail` в `files.skill_profiles` | Исправьте перечисленные поля по [таблице полей](#fields) и повторите команду. |
| `skill '<скилл>' is not installed in .harness/skills` | Уберите скилл из профиля или установите capability, которая его даёт. |
| `references ../<скилл>/ but '<скилл>' is not in the profile` | Добавьте скилл в профиль: без него скилл не работает. |
| `mentions /<скилл> outside the profile` (`warn`) | Добавьте скилл в профиль или в `ignore_mentions`. |
| `worker.roles: unknown role '<роль>'` | Укажите роль из `.harness/orchestration/roles/`. |
| `warn` о расхождении каталогов профилей | Выполните `harness health --fix` или `harness update`. |
| `изоляция не гарантирована для runtime claude` (`warn`) | Ожидаемое предупреждение при любом профиле: в linked worktree без ссылки `.claude/skills` Claude Code находит полный набор скиллов main checkout через Git. Для своего worktree выполните `harness worktree-skills`; внешнему worker-у ссылку ставит adapter. |
| `стартовый контекст превышает бюджет` (`warn`) | Сократите крупнейшие источники, уберите скиллы из профиля или поднимите порог. |

Каталоги профилей и resolved-файл собирает harness: не правьте их вручную, правьте
`.harness/skill-profiles.json`.

## Настройка с агентом {#agent-setup}

??? quote ah-skill-text "Промпт для агента: профили скиллов и бюджет контекста"

    ```text
    Help me configure skill profiles and the startup context budget.

    Follow repository instructions. Keep questions, choices and user-facing summaries in Russian.
    Read .harness/skill-profiles.json if present, .harness/skill-profiles.schema.json, the installed
    skill list in .harness/skills, installed roles in .harness/orchestration/roles when present,
    and the skill profile settings and runtime discovery documentation.
    Never read auth files or request, print, copy or store token/key values.
    Ask only for unresolved facts, one question at a time. Offer 2-4 concrete choices
    plus «Другое», with one consequence each. Put an evidence-based recommendation
    first and mark it «Рекомендуется»; otherwise ask for the missing fact.

    Run harness context-budget . and show the current totals before proposing profiles.
    Ask which skills the interactive session needs and which roles need their own profile.
    Keep hard ../<skill>/ dependencies inside each profile; for /<skill> mentions ask whether
    to add the skill or list it in ignore_mentions. Explain that a profile is not a security
    boundary and that in-process roles and Claude Code subagents see the interactive set.
    Propose budget thresholds only from measured totals and say they only warn.
    Preserve unrelated configuration. Show the exact proposed diff and assumptions.
    Wait for approval, then apply only that diff with Edit/Write. Run harness update . and
    harness health ., then report files.skill_profiles and files.context_budget.
    A skipped check is not a pass. Do not edit generated profile directories or the resolved
    file, install skills, change Git, commit or open a PR.
    ```

<span id="related"></span>

## Смотрите также {#see-also}

- [Обнаружение skills и профили](../../runtime-discovery.md): как профиль попадает в main checkout, worktree и внешний worker.
- [Роли и транспорт](orchestration/roles.md): роли оркестрации и их транспорт.
- [CLI и конфигурация](../../reference/cli.md): команды `context-budget` и `worktree-skills`.
- [Свои скиллы и pipeline](../../guides/flow/build.md): профили ресурсов для стадий своего flow.
- [Start Project](../../skills/start-project.md): первичная настройка профилей и бюджета.
