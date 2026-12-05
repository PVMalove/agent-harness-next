"""The console's Help section: a short Russian guide to the sections, keys and safety rules.

Plain Markdown, stdlib-only, so it is testable without textual; the `help.snapshot` of the console
server serves it and the TUI screen screens/help.py renders it."""

from __future__ import annotations

from dataclasses import dataclass

HELP_MARKDOWN = """\
# Справка по консоли

Консоль — интерактивная оболочка над CLI `harness` и coordinator оркестрации. Рядом с каждым
действием показан CLI-эквивалент: консоль запускает тот же процесс и не повторяет его логику.

## Окно консоли

- Верхняя панель показывает версию консоли, проект и ветку.
- Главное меню слева открывает разделы клавишами `0`–`9` или стрелками и `Enter`.
  Текущий раздел отмечен линией слева; подчёркивание показывает фокус клавиатуры.
- В узком терминале меню открывается кнопкой `≡`; контекст следует под содержимым.
- Хлебные крошки показывают путь. Все сегменты, кроме текущего, открываются как ссылки.
- Контекстная панель содержит факты выбранного проекта; длинные значения доступны с прокруткой.
- Нижняя строка показывает клавиши текущего экрана. `Tab` и `Shift+Tab` перемещают фокус,
  `Esc` возвращает назад или отменяет действие. На главной `Esc` ничего не закрывает.

Выбор пункта меню, вкладки или сессии не запускает команду.

Меню — плоский список, перед названием стоит клавиша раздела. `0`–`9` открывают прежние
разделы, а `b`, `w` и `p` — доску задач, ход работы и публикацию.

## Разделы

| Клавиша | Раздел | Что внутри |
| --- | --- | --- |
| `0` | Главная | Проблемы проекта, рабочие сессии, проверки и контекст проекта. |
| `1` | Открыть проект | Путь, проверка Git-проекта и план init/adopt/update перед подтверждением. |
| `2` | Обновить Harness | Установленная и доступная версии, дрейф, diff, режим обновления и подтверждённый запуск. |
| `3` | Диагностика | Отчёт `harness health`, онлайн-проверки, `--fix` и экспорт в Markdown. |
| `4` | Harness | Установка и команды CLI: init, update (в том числе `--force-managed-files` и `--force-seed-files`), diff, adopt, очистка soft/hard (план и применение), удаление харнесса, registry, list, health, Repo Map, ledger. |
| `5` | Оркестрация | Статистика конвейера, история batch по состояниям (Enter открывает хронологию) и команды coordinator. Кнопки раздела открывают «Доску задач» (спеки, колонки, фильтры и карточка тикета), «Ход работы» (сессии и наблюдаемые шаги) и «Публикацию» (кандидат, PR/MR и preflight без создания PR). |
| `6` | Отчёты | Стадии и отчёты ролей из ledger с фильтрами (на узком терминале фильтры и batch свёрнуты), хронология batch и QA-логи. |
| `7` | Repo Map | Карта для HEAD: сводка, дерево файлов со статусом парсера, символы, связи (на узком терминале — раскрывающийся блок) и хабы. Вкладка «Диагностики» проверяет полноту карты; «Настройки»: режим minimal / full, парсеры языков и память проекта. |
| `8` | Настройка | Шаги `project.json` и `orchestration.json`, черновик, проверка и diff, версии и откат, необязательные CLI-подсказки. |
| `9` | Справка | Окно консоли, разделы, клавиши, статусы, безопасность и документация. |
| `b` | Доска задач | Спеки, список тикетов по статусам, фильтры и карточка тикета с промптом; трекер только читается. |
| `w` | Ход работы | Сессии worker, наблюдаемые шаги и доступы без запуска нового процесса. |
| `p` | Публикация | Batch, PR/MR, кандидат и preflight; PR и merge остаются человеку. |

## Клавиши

Заголовок показывает версию консоли, ветку и commit выбранного проекта; commit обновляется
при смене цели. «Открыть проект» (Open project) на главном экране проверяет путь и план
init/adopt/update. Установка требует подтверждения и делает выбранный Git-проект целью всех
экранов. Конфликты discovery-путей и управляемых файлов нужно разобрать до установки.

| Клавиша | Действие |
| --- | --- |
| `↑` `↓` `Enter` | Выбор пункта меню |
| `0` | Вернуться на главный экран |
| `1` | Открыть или подключить проект |
| `2` | Открыть экран обновления Harness: версии, дрейф, diff, режим и подтверждённый запуск |
| `3`–`9` | Открыть соответствующий раздел из таблицы выше с любого экрана общего каркаса |
| `r` / `o` | Офлайн- / онлайн-проверки на главном экране и в Диагностике; `r` в Reports обновляет списки |
| `p` | Открыть или подключить проект; «Публикация» в Оркестрации |
| `y` | Скопировать полную CLI-строку выбранной команды (Harness, Orchestration) |
| `Tab` | Следующий элемент экрана |
| `Esc` | Назад или отмена |
| `e` | Экспорт в Markdown |
| `j` | Экспорт Repo Map в JSON |
| `b` | «Доска задач» с любого экрана |
| `t` | Хронология batch в карточке отчёта |
| `u` | Построение карты в Repo Map |
| `w` | «Ход работы» в Оркестрации |
| `Ctrl+O` | Весь вывод инструментов во вкладке «Сессия» «Хода работы»; повторное нажатие сворачивает его |
| `F3` | QA-логи в Reports |
| `F1` | Эта справка с любого экрана |
| `F2` | Язык меню: русский / English (по умолчанию из `HARNESS_CONSOLE_LANG`) |
| `Ctrl+P` | Палитра команд |
| `Ctrl+Q` | Выход |

## Статусы

Статус всегда показан символом и подписью. Цвет только дополняет их. Исключение — список
рабочих сессий в «Ходе работы» TUI: там только символ, а подпись выбранной сессии — в строке
ledger справа.

| Символ | Сессии и действия |
| --- | --- |
| ✔ | Принято или успешно; «Отчёт получен» ещё не означает, что он принят. |
| ▶ | Выполняется. |
| Ⅱ | Приостановлено, запускается, отменено или завершено — смотрите подпись. |
| ○ | Не начато или готово к запуску. |
| ✖ | Ошибка или работа заблокирована. Причина доступна в деталях. |
| ⚠ | Предупреждение, нет подтверждения или требуется разрешение. |
| × | Batch помечен на удаление («Удаляется»). |

Статусы проверок: ✔ ok — успешно; ⚠ warn — предупреждение; ✖ fail — ошибка;
○ skipped — проверка пропущена, а не завершилась успешно. Отсутствие данных не заменяется нулём.

## Безопасность

- Команды из «Как исправить» консоль только показывает — запускайте их вручную.
- Перед необратимыми действиями консоль переспрашивает; отмена ничего не запускает.
- Harness показывает фактический план очистки: размер и число файлов по категориям, пропуски и дополнения hard. Изменившийся после подтверждения список удаления требует нового плана.
- Строки worktree показывают dirty counts и причины защиты. Удаление повторно проверяет активные batch, возраст, Git и сохранность коммитов на origin; ветка и PR остаются.
- stdout/stderr команд Harness поступают по мере чтения. Уход со страницы не останавливает уже запущенную команду; повторное открытие показывает тот же запуск и полный результат. Новый запуск доступен после фактического завершения.
- `ledger reset`, hard cleanup и удаление харнесса требуют ввести `RESET`, `HARD` или `UNINSTALL`.
- «Исправить» (Diagnostics) выполняет только `health --fix` и требует повторного нажатия.
- Экспорты сохраняются в `docs/tasks/` и никогда не перезаписываются.
- Мастер пишет JSON только после итогового подтверждения и сохраняет предыдущую версию.
- Версии находятся в `.harness/config_versions/`; они переживают cleanup. Откат восстанавливает оба файла, включая отсутствие файла.
- ИИ по умолчанию выключен. Проверка CLI не обращается к модели; запрос запускается отдельной кнопкой через существующий login Codex/Claude Code CLI.
- Недоступный CLI не блокирует мастер. ИИ-рекомендация принимается в черновик; автоматического запуска предложенных команд нет.

## Документация

- Команды и флаги: `harness --help`
- Контракт оркестрации и роли: `.harness/orchestration/playbook.md`
- Настройки `orchestration.json`: `.harness/orchestration/README.md`

## Частые вопросы

### Почему «пропущено» не считается успехом?

Пропущенная проверка не выполнялась и ничего не доказала. Консоль показывает её отдельно и не засчитывает как пройденную.

### Что такое stale?

Факт старше своего срока: heartbeat воркера, аренда QA lane или кэш снимка. Stale означает «перепроверьте», а не «сломано».

### Почему офлайн и онлайн проверки разные?

Офлайн-проверки читают только локальные файлы. Онлайн-проверки обращаются к трекеру и GitHub и запускаются отдельно.

### Что считается evidence?

Записанный результат команды: отчёт воркера в ledger, прогон QA, проверка CI. Текст в чате evidence не является.
"""


HELP_MARKDOWN_EN = """\
# Console guide

The console is an interactive shell over the `harness` CLI and the orchestration coordinator. Next
to each action the CLI equivalent is shown: the console runs the same process and does not repeat
its logic.

## Console window

- The header shows the console version, project and branch.
- The main menu on the left opens sections with `0`–`9` or the arrow keys and `Enter`.
  A line on the left marks the current section; an underline marks keyboard focus.
- On a narrow terminal, `≡` opens the menu and context follows the content.
- Breadcrumbs show the path. Every segment except the current one is a link.
- The context panel shows facts about the selected project; long values remain accessible by scrolling.
- The footer shows the current screen's keys. `Tab` and `Shift+Tab` move focus;
  `Esc` goes back or cancels. On Home, `Esc` closes nothing.

Selecting a menu item, tab or session never runs a command.

The menu is a flat list with each section's key in front of its name. `0`–`9` open the
original sections, while `b`, `w` and `p` open the task board, agent activity and publish.

## Sections

| Key | Section | What is inside |
| --- | --- | --- |
| `0` | Home | Project issues, working sessions, checks and project context. |
| `1` | Open project | Path, Git project checks and an init/adopt/update plan before confirmation. |
| `2` | Update Harness | Installed and available versions, drift, diff, update mode and a confirmed run. |
| `3` | Diagnostics | The full `harness health` report, online checks, `--fix` and export to Markdown. |
| `4` | Harness | Installation state and CLI commands: init, update (including `--force-managed-files` and `--force-seed-files`), diff, adopt, soft/hard cleanup (plan and apply), Harness removal, registry, list, health, Repo Map, ledger. |
| `5` | Orchestration | Pipeline statistics, batch history by state (Enter opens the timeline) and coordinator commands. Its buttons open the task board (specs, columns, filters and a ticket card), agent activity (sessions and observed steps) and publish (candidate, PR/MR and preflight without opening a PR). |
| `6` | Reports | Stages and role reports from the ledger with filters (on a narrow terminal the filters and batches are folded), the batch timeline and QA logs. |
| `7` | Repo Map | The map for HEAD: summary, file tree with parser status, symbols, relations (a foldable block on a narrow terminal) and hubs. Diagnostics checks map completeness; Settings covers minimal / full mode, language parsers and project memory. |
| `8` | Configuration | `project.json` and `orchestration.json` steps, draft, check and diff, versions and restore, optional CLI hints. |
| `9` | Help | Console window, sections, keys, statuses, safety and documentation. |
| `b` | Task board | Specs, tickets listed by status, filters and a ticket card with the prompt; the tracker is read-only. |
| `w` | Agent activity | Worker sessions, observed steps and access without starting a new process. |
| `p` | Publish | Batches, PR/MR, candidate and preflight; the PR and merge remain human actions. |

## Keys

The header shows the console version, the branch and the commit of the selected project; the commit
follows the target when it changes. “Open project” on the home screen checks the path and the
init/adopt/update plan. Installation needs confirmation and makes the chosen Git project the target of
every screen. Conflicts in discovery paths and managed files must be resolved before installing.

| Key | Action |
| --- | --- |
| `↑` `↓` `Enter` | Choose a menu item |
| `0` | Back to the home screen |
| `1` | Open or connect a project |
| `2` | Open the Harness update screen: versions, drift, diff, mode and a confirmed run |
| `3`–`9` | Open the corresponding section in the table above from any shared-shell screen |
| `r` / `o` | Offline / online checks on the home screen and in Diagnostics; `r` in Reports refreshes the lists |
| `p` | Open or connect a project; Publish in Orchestration |
| `y` | Copy the full CLI line of the selected command (Harness, Orchestration) |
| `Tab` | Next element on the screen |
| `Esc` | Back or cancel |
| `e` | Export to Markdown |
| `j` | Export the Repo Map to JSON |
| `b` | Task board from any screen |
| `t` | Batch timeline in a report card |
| `u` | Build the map in Repo Map |
| `w` | Agent activity in Orchestration |
| `Ctrl+O` | Full tool output on the Session tab of Agent activity; press again to fold it |
| `F3` | QA logs in Reports |
| `F1` | This guide from any screen |
| `F2` | Menu language: Russian / English (default from `HARNESS_CONSOLE_LANG`) |
| `Ctrl+P` | Command palette |
| `Ctrl+Q` | Quit |

## Statuses

A status always has a symbol and a label. Colour is supplementary. The one exception is the TUI
list of working sessions in Agent activity: it shows the symbol alone, and the label of the selected
session is in the ledger line on the right.

| Symbol | Sessions and actions |
| --- | --- |
| ✔ | Accepted or successful; “Report received” does not mean the report has been accepted. |
| ▶ | Running. |
| Ⅱ | Paused, starting, cancelled or finished; read the label. |
| ○ | Not started or ready to start. |
| ✖ | Error or work blocked. Details explain the reason. |
| ⚠ | Warning, unconfirmed state or permission pending. |
| × | The batch is marked for deletion (“Being deleted”). |

Check statuses: ✔ ok — successful; ⚠ warn — warning; ✖ fail — error;
○ skipped — the check was skipped, not successful. Missing data is never replaced with zero.

## Safety

- The console only shows the “How to fix” commands — run them yourself.
- Before irreversible actions the console asks again; cancelling runs nothing.
- Harness shows the actual cleanup plan: bytes and file counts by category, skipped paths and hard-mode additions. A deletion set changed after confirmation requires a new preview.
- Worktree rows show dirty counts and protection reasons. Removal rechecks active batches, age, Git and commits preserved on origin; it keeps the branch and PR.
- Harness stdout/stderr appear as they are read. Leaving the page keeps an already running command alive; reopening shows the same invocation and complete result. A new invocation is admitted only after physical completion.
- `ledger reset`, hard cleanup and Harness removal require typing `RESET`, `HARD` or `UNINSTALL`.
- “Fix” (Diagnostics) runs only `health --fix` and needs a second press.
- Exports are saved to `docs/tasks/` and are never overwritten.
- The wizard writes JSON only after the final confirmation and keeps the previous version.
- Versions live in `.harness/config_versions/`; they survive cleanup. Restore brings back both files, including a missing one.
- AI is off by default. The CLI check does not call the model; a request runs from a separate button through the existing Codex/Claude Code CLI login.
- An unavailable CLI does not block the wizard. An AI recommendation is accepted into the draft; suggested commands are never run automatically.

## Documentation

- Commands and flags: `harness --help`
- Orchestration contract and roles: `.harness/orchestration/playbook.md`
- `orchestration.json` settings: `.harness/orchestration/README.md`

## FAQ

### Why is "skipped" not a success?

A skipped check did not run and proved nothing. The console shows it apart and never counts it as passed.

### What is stale?

A fact older than its limit: a worker heartbeat, a QA lane lease or a snapshot cache. Stale means "check again", not "broken".

### Why do offline and online checks differ?

Offline checks read local files only. Online checks call the tracker and GitHub and run separately.

### What counts as evidence?

A recorded command result: a worker report in the ledger, a QA run, a CI check. Chat text is not evidence.
"""


def help_markdown(language: str) -> str:
    """The guide in `language`."""
    return HELP_MARKDOWN_EN if language == "en" else HELP_MARKDOWN


HELP_LANGUAGES = ("ru", "en")
_FIELDS = frozenset({"language", "intro", "sections"})
_SECTION_FIELDS = frozenset({"title", "markdown"})


@dataclass(frozen=True)
class HelpSections:
    """The guide in one language: the introduction before its first `## ` heading and each
    section as its title and its Markdown, heading included. `to_payload` and `from_payload` are
    the wire codec of a `help.snapshot` reply; reading it back is strict, so a reply off the
    schema is a `ValueError`."""

    language: str
    intro: str
    sections: tuple[tuple[str, str], ...]

    def to_payload(self) -> dict[str, object]:
        """The JSON object of a `help.snapshot` reply."""
        return {
            "language": self.language,
            "intro": self.intro,
            "sections": [
                {"title": title, "markdown": body} for title, body in self.sections
            ],
        }

    @classmethod
    def from_payload(cls, payload: object) -> HelpSections:
        """The sections of a `help.snapshot` reply; anything off the schema is a `ValueError`."""
        if not isinstance(payload, dict) or set(payload) != _FIELDS:
            raise ValueError("help snapshot fields")
        language, intro, sections = (
            payload["language"],
            payload["intro"],
            payload["sections"],
        )
        if language not in HELP_LANGUAGES or not isinstance(intro, str):
            raise ValueError("help snapshot language or intro")
        if not isinstance(sections, list) or not all(
            isinstance(item, dict)
            and set(item) == _SECTION_FIELDS
            and all(isinstance(part, str) for part in item.values())
            for item in sections
        ):
            raise ValueError("help snapshot sections")
        return cls(
            language,
            intro,
            tuple((item["title"], item["markdown"]) for item in sections),
        )


def help_sections(language: str) -> HelpSections:
    """The guide in `language` (one of `HELP_LANGUAGES`) split at its `## ` headings."""
    intro, *parts = help_markdown(language).split("\n## ")
    return HelpSections(
        language,
        intro,
        tuple((part.split("\n", 1)[0], "## " + part) for part in parts),
    )
