"""Раздел Harness: команды харнесса и обслуживания ledger из `harness.console.kernel.catalog.HARNESS_COMMANDS`,
доступные для запуска в текущем репозитории, каждая с отображением эквивалента CLI. Обратимые команды
без параметров запускаются немедленно; любые другие команды открывают модальный экран `CommandFormScreen`,
запрашивающий параметры, поясняющий причины подтверждения для необратимых действий и требующий ввода
контрольного слова (например, RESET). Отмена формы ничего не выполняет.

Состояние, дрейф, использование конвейера и факты обслуживания экран читает у сервера консоли
(`harness.snapshot`, `harness.maintenance`), а каждая команда выполняется job сервера
(`ServerJobRunner`): локальный `process_argv` нужен только для строки CLI на экране.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from subprocess import CompletedProcess
from typing import Callable, Mapping, Sequence, NoReturn
from collections import Counter

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import ActiveBinding, Binding
from textual.containers import Grid, Horizontal, Vertical, VerticalScroll
from textual.message import Message
from textual.widgets import Button, Collapsible, Input, ListItem, ListView, Static

from ...kernel import brand, i18n
from .. import icons
from .. import stats as console_stats
from ...kernel.catalog import (
    HARNESS_COMMANDS,
    CONFIRMATION_REASONS,
    REVERSIBILITY_LABELS,
    Reversibility,
    CatalogEntry,
    process_argv,
)
from harness.cleanup import plan_digest
from ...kernel.maintenance import (
    MaintenanceView,
    summary_text,
    reason_text,
    format_size,
)
from ...kernel.runner import HarnessRun
from ..client import HarnessFacts, ScreenClient
from ..server_api import ServerJobRunner
from ..shell import SHELL_CSS, ConsoleShell, Fold, SectionCard
from ..widgets import KpiGrid
from .commands import (
    CommandForm,
    CommandMenuScreen,
    call_from_worker,
    short_repo,
    harness_runs,
    render_result,
)

_OTHER_GROUP = "Прочее"
_GROUPS = {
    **dict.fromkeys(
        (
            "init",
            "update",
            "update-force-managed",
            "update-force-seed",
            "adopt",
        ),
        "Установка и обновление",
    ),
    **dict.fromkeys(
        ("diff", "health", "health-fix", "health-online-fix", "verify"),
        "Проверки",
    ),
    **dict.fromkeys(("registry", "lock-project-skills", "list"), "Скиллы"),
    **dict.fromkeys(("repo-map", "parser-bundle"), "Repo Map"),
    **dict.fromkeys(
        (
            "cleanup",
            "cleanup-hard",
            "cleanup-apply",
            "cleanup-hard-apply",
            "uninstall",
            "uninstall-apply",
            "worktree-remove",
        ),
        "Очистка и удаление",
    ),
    **dict.fromkeys(("ledger-migrate", "ledger-clean", "ledger-reset"), "Ledger"),
}
_GROUP_ORDER = list(dict.fromkeys(_GROUPS.values())) + [_OTHER_GROUP]


def _group_rank(key: str) -> int:
    return _GROUP_ORDER.index(_GROUPS.get(key, _OTHER_GROUP))


_HIDDEN_COMMANDS = {
    "init",
    "update",
    "update-force-managed",
    "update-force-seed",
    "adopt",
}


class HarnessCommandList(ListView):
    """Mouse selection is read-only; Enter is a separate, explicit activation."""

    BINDINGS = [
        Binding("enter", "select_cursor", "Запустить"),
        Binding("up", "cursor_up", "Выбор", key_display="↑↓"),
        Binding("down", "cursor_down", show=False),
    ]

    class Activate(Message):
        def __init__(self, item: ListItem) -> None:
            super().__init__()
            self.item = item

    def action_select_cursor(self) -> None:
        if self.highlighted_child is not None:
            self.post_message(self.Activate(self.highlighted_child))


def _no_local_runner(argv: Sequence[str], **kwargs: object) -> NoReturn:
    """Harness commands run only as console server jobs; nothing starts a local process."""
    raise OSError("команды Harness выполняет сервер консоли")


class CommandFormScreen(CommandForm):
    """Модальная форма параметров для команд раздела Harness."""

    BINDINGS = [Binding("f2", "app.toggle_language", "RU/EN", show=False)]

    def __init__(
        self,
        entry: CatalogEntry,
        repo: Path,
        *,
        client: ScreenClient | None = None,
        values: Mapping[str, str] | None = None,
    ) -> None:
        """Инициализирует форму параметров команды каталога для репозитория; факты
        подтверждения очистки и удаления worktree она читает у сервера консоли через `client`,
        без него такая команда не подтверждается."""
        super().__init__()
        self.entry = entry
        self.repo = repo
        self._client = client
        self._values = dict(values or {})
        self._facts_required = entry.key in (
            "cleanup-apply",
            "cleanup-hard-apply",
            "worktree-remove",
        )
        self._facts_ready = not self._facts_required
        self._facts_error = ""
        self._facts_epoch = 0
        self._approved_digest = ""
        self._facts_text: Callable[[str], str] = lambda language: ""

    def compose(self) -> ComposeResult:
        """Формирует структуру виджетов формы ввода параметров команды."""
        entry = self.entry
        with Vertical(id="command-form"):
            with VerticalScroll(id="command-form-body"):
                yield from self.form_header(
                    entry.title,
                    short_repo(entry.cli_line(self.repo), self.repo).replace(
                        "$REPO", "…"
                    ),
                    entry.reversibility,
                    warning_cli=True,
                )
                if self._facts_required:
                    yield Static(
                        "…",
                        id="maintenance-confirmation",
                        classes="no-i18n",
                        markup=False,
                    )
                for name in entry.inputs:
                    yield Static(name, id=f"label-{name}", markup=False)
                    yield Input(
                        value=self._values.get(name, ""),
                        placeholder=name,
                        id=f"input-{name}",
                    )
                if entry.typed_confirmation is not None:
                    yield Static(
                        f"Введите {entry.typed_confirmation}",
                        id="label-confirmation",
                        markup=False,
                    )
                    yield Input(
                        placeholder=f"Введите {entry.typed_confirmation}",
                        id="typed-confirmation",
                    )
            # Outside the scrolling body: Run and the error stay visible however long the form is.
            yield from self.form_buttons(entry.reversibility)

    CSS = """
    CommandFormScreen #command-form { max-height: 95%; }
    CommandFormScreen #command-form-body { max-height: 65vh; }
    CommandFormScreen #form-cli { color: $warning; text-style: none; }
    CommandFormScreen #form-error { height: auto; min-height: 1; }
    """

    def on_mount(self) -> None:
        self._validate()
        if self._facts_required:
            self._refresh_facts()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "input-worktree" and self.is_mounted:
            self._refresh_facts()
        self._validate()

    def _refresh_facts(self) -> None:
        self._facts_epoch += 1
        epoch = self._facts_epoch
        self._facts_ready = False
        self._facts_error = ""
        value = (
            self.query_one("#input-worktree", Input).value.strip()
            if self.entry.key == "worktree-remove"
            else ""
        )
        self._validate()

        def load() -> None:
            digest, error = "", ""
            render: Callable[[str], str]
            try:
                # Fresh facts: the confirmation binds to what the server would delete now.
                if self._client is None:
                    raise ValueError("maintenance facts need the console server")
                view, failure = self._client.harness_maintenance(force=True)
                if view is None:
                    raise ValueError(failure or "maintenance facts unavailable")
                if self.entry.key == "worktree-remove":
                    if view.worktree_error:
                        raise ValueError(view.worktree_error)
                    path = Path(value).expanduser()
                    path = (path if path.is_absolute() else self.repo / path).resolve()
                    fact = next(
                        (item for item in view.worktrees if item.path == path),
                        None,
                    )
                    error = fact.reason if fact else "worktree is not registered"
                    size = view.tree_sizes.get(path) if fact else None
                    size_label = format_size(size.bytes) if size else "?"

                    def render(language: str) -> str:
                        dirty = (
                            str(fact.dirty) if fact and fact.dirty is not None else "?"
                        )
                        return (
                            f"{path}\n{reason_text(error, language)} · dirty: {dirty} · {size_label}\n"
                            + (
                                "Ветка и PR останутся."
                                if language == "ru"
                                else "The branch and PR are kept."
                            )
                        )
                else:
                    summary = (
                        view.hard
                        if self.entry.key == "cleanup-hard-apply"
                        else view.soft
                    )
                    digest = plan_digest(summary.plan)

                    def render(language: str) -> str:
                        return summary_text(summary, language)
            except Exception as exc:
                error = str(exc)

                def render(language: str) -> str:
                    return error

            def apply() -> None:
                if epoch != self._facts_epoch or not self.is_mounted:
                    return
                self._facts_ready = True
                self._facts_error = error
                self._approved_digest = digest
                self._facts_text = render
                if self.entry.key == "worktree-remove":
                    self.query_one("#form-cli", Static).update(
                        "$ " + self.entry.cli_line(self.repo, {"worktree": value})
                    )
                self.query_one("#maintenance-confirmation", Static).update(
                    render(getattr(self.app, "language", "ru"))
                )
                self._validate()

            call_from_worker(self, apply)

        self.run_worker(load, thread=True, group="maintenance-confirmation")

    def on_unmount(self) -> None:
        self._facts_epoch += 1
        self.workers.cancel_node(self)

    def _validation(self) -> tuple[dict[str, str], str]:
        values = {
            name: self.query_one(f"#input-{name}", Input).value.strip()
            for name in self.entry.inputs
        }
        missing = [name for name, value in values.items() if not value]
        word = self.entry.typed_confirmation
        if missing:
            return values, f"Заполните: {', '.join(missing)}"
        if (
            word is not None
            and self.query_one("#typed-confirmation", Input).value != word
        ):
            return values, f"Для запуска введите {word}"
        if not self._facts_ready:
            return values, "…"
        if self._facts_error:
            return values, reason_text(
                self._facts_error, getattr(self.app, "language", "ru")
            )
        if self._approved_digest:
            values["__plan_digest"] = self._approved_digest
        return values, ""

    def _validate(self) -> None:
        _, error = self._validation()
        self.query_one("#run", Button).disabled = bool(error)
        self._error(i18n.tr_text(getattr(self.app, "language", "ru"), error))

    def sync_language(self) -> None:
        language = getattr(self.app, "language", "ru")
        self.query_one("#command-form-body > Static", Static).update(
            Text(i18n.tr(language, self.entry.title), style="bold")
        )
        if self.entry.needs_confirmation:
            self.query_one("#confirmation-reason", Static).update(
                Text(
                    i18n.tr_text(
                        language, CONFIRMATION_REASONS[self.entry.reversibility]
                    ),
                    style=brand.PALETTE["warning"],
                )
            )
        if self._facts_required:
            self.query_one("#maintenance-confirmation", Static).update(
                self._facts_text(language)
            )
        self._validate()

    def _submit(self) -> None:
        values, error = self._validation()
        if error:
            self._validate()
        else:
            self.dismiss(values)


class HarnessScreen(ConsoleShell, CommandMenuScreen):
    """Экран раздела Harness на общей оболочке консоли: меню доступных команд харнесса и
    обслуживания ledger."""

    CRUMB = "Harness"
    CANCEL_OWN_WORKERS_ONLY = True
    CRUMBS = "Главная › Harness"
    SECTION = "Harness"
    NARROW_FOOTER_KEYS = ("escape", "enter", "y")

    BINDINGS = [Binding("y", "copy_cli", "Копировать CLI")]
    CSS = SHELL_CSS + brand.shell_css("""
    HarnessScreen #harness-page { height: 1fr; padding: 0 2; }
    HarnessScreen #command-body { margin-top: 1; }
    HarnessScreen #harness-title { height: 1; text-style: bold; }
    HarnessScreen #harness-subtitle { height: 1; color: $text-muted; }
    HarnessScreen .section-card { border: round $border-subtle; padding: 0 1; height: auto; margin: 0; }
    HarnessScreen #harness-state, HarnessScreen #harness-usage { height: auto; }
    HarnessScreen #harness-usage { color: $text-muted; }
    HarnessScreen #maintenance-fold { height: auto; max-height: 12; margin: 0; padding: 0 1; }
    HarnessScreen #maintenance-fold.-collapsed { height: 1; border: none; }
    HarnessScreen #maintenance-fold > Contents { height: auto; max-height: 10; padding: 0; }
    HarnessScreen #maintenance-scroll { height: auto; max-height: 8; }
    HarnessScreen #maintenance-summary { height: auto; }
    HarnessScreen #maintenance-actions, HarnessScreen .worktree-row { height: 1; }
    HarnessScreen #maintenance-worktrees { height: auto; }
    HarnessScreen .worktree-label { width: 1fr; height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    HarnessScreen #maintenance-fold Button { height: 1; min-height: 1; min-width: 0; border: none; padding: 0 1; }
    HarnessScreen.-narrow #maintenance-fold { height: 7; }
    HarnessScreen.-narrow #maintenance-fold.-collapsed { height: 1; }
    HarnessScreen #command-body { height: auto; grid-size: 1; margin-bottom: 1; }
    HarnessScreen.-wide #command-body, HarnessScreen.-spacious #command-body { grid-size: 2; grid-columns: 3fr 2fr; grid-rows: auto; grid-gutter: 0 1; }
    HarnessScreen #command-list, HarnessScreen #detail-fold { width: 100%; height: 100%; }
    HarnessScreen #command-filters { height: 1; }
    HarnessScreen #command-filters Button { min-width: 0; padding: 0 1; }
    HarnessScreen #command-filters .-on { background: $selection-background; color: $selection-foreground; }
    HarnessScreen #command-menu { height: auto; min-height: 2; margin: 0; padding: 0; border: none; background: transparent; }
    HarnessScreen #command-menu:focus { border: none; }
    HarnessScreen #command-menu > ListItem { height: 1; padding: 0; border-left: solid transparent; text-style: none; }
    HarnessScreen #command-menu > ListItem.-highlight { background: $selection-background; border-left: solid $primary; text-style: none; }
    HarnessScreen #command-menu Static { height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    HarnessScreen #command-menu Horizontal { height: 1; }
    HarnessScreen .command-label { width: 1fr; }
    HarnessScreen .command-risk { width: auto; padding-left: 1; }
    HarnessScreen .group-title { color: $text-muted; text-style: bold; }
    HarnessScreen #detail-fold > CollapsibleTitle { display: none; }
    HarnessScreen #detail-fold > Contents { height: auto; padding: 0; }
    HarnessScreen #command-detail-scroll { height: auto; padding: 0 1; }
    HarnessScreen #command-detail { height: auto; }
    HarnessScreen #command-risk { height: auto; padding: 0 1; border: round $warning; background: transparent; color: $warning; }
    HarnessScreen #command-risk.-safe { border: round $success; color: $success; }
    HarnessScreen #command-risk.-deletes { border: round $error; color: $error; }
    HarnessScreen #command-cli { height: auto; border: round $component-border; padding: 0 1; background: transparent; }
    HarnessScreen #copy-hint { height: 1; color: $text-muted; }
    HarnessScreen #command-actions { height: auto; }
    HarnessScreen #command-actions Button { margin-right: 1; }
    HarnessScreen #command-run { background: transparent; color: $primary; border: round $primary; }
    HarnessScreen #command-run:hover, HarnessScreen #command-run:focus { background: transparent; border: round $primary; color: $primary; }
    HarnessScreen #run-status { height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    HarnessScreen #run-feedback { height: auto; max-height: 1; color: $warning; text-wrap: nowrap; text-overflow: ellipsis; }
    HarnessScreen #output-fold { height: 12; }
    HarnessScreen #output-fold.-collapsed { height: 1; border: none; padding: 0 1; }
    HarnessScreen #output-fold > Contents { height: 1fr; padding: 0; }
    HarnessScreen #command-output-scroll { height: 1fr; }
    HarnessScreen #command-output { height: auto; }
    HarnessScreen.-narrow #harness-page { padding: 0 1; }
    HarnessScreen.-narrow #harness-subtitle { display: none; }
    HarnessScreen.-narrow #command-list { height: auto; }
    HarnessScreen.-narrow #detail-fold { height: 7; }
    HarnessScreen.-narrow #detail-fold.-collapsed { height: 1; border: none; padding: 0 1; }
    HarnessScreen.-narrow #detail-fold > CollapsibleTitle { display: block; }
    HarnessScreen.-narrow #command-risk { padding: 0; border: none; }
    HarnessScreen.-narrow #command-actions Button { height: 1; border: none; min-height: 1; }
    HarnessScreen.-narrow #output-fold { height: 5; }
    HarnessScreen.-narrow #output-fold.-collapsed { height: 1; }
    """)

    def __init__(
        self,
        repo: Path,
        *,
        client: ScreenClient,
        catalog: Sequence[CatalogEntry] = HARNESS_COMMANDS,
    ) -> None:
        """Инициализирует экран раздела Harness со списком доступных команд над клиентом
        сервера консоли."""
        super().__init__(repo, command_runner=_no_local_runner)
        self._client = client
        # None until the server answers `harness.snapshot`; then the error stays empty.
        self._facts: HarnessFacts | None = None
        self._facts_error = ""
        self._facts_epoch = 0
        self._filter = "all"
        # Command groups the operator opened; every group starts folded.
        self._open_groups: set[str] = set()
        self._selected_key: str | None = None
        self._detail_ready: str | None = None
        self._rebuilding = False
        self._menu_lock = asyncio.Lock()
        self._last_narrow: bool | None = None
        self._owned_run: HarnessRun | None = None
        self._rendered_run: tuple[int, str, str, int] | None = None
        self._maintenance: MaintenanceView | None = None
        self._maintenance_error = ""
        self._maintenance_epoch = 0
        self._tree_paths: dict[str, Path] = {}
        self._refresh_after_run = 0
        self._receiving = True
        # A command whose script is absent here (e.g. verify outside the harness repository)
        # would only ever fail with "can't open file", so it is not offered.
        self._entries = {
            entry.key: entry
            for entry in catalog
            if entry.key not in _HIDDEN_COMMANDS and entry.available(repo)
        }

    @property
    def active_bindings(self) -> dict[str, ActiveBinding]:
        bindings = super().active_bindings
        order = (
            "escape",
            "up",
            "down",
            "enter",
            "y",
            "f1",
            "f2",
            self.app.COMMAND_PALETTE_BINDING,
        )
        return {key: bindings[key] for key in order if key in bindings}

    @property
    def narrow(self) -> bool:
        return self.app.size.width < brand.NARROW_WIDTH

    def _t(self, text: str) -> str:
        return icons.tr_text(self._language, text)

    def compose_strip(self) -> ComposeResult:
        yield Static(f"Проект: {self.repo.name}", id="harness-project", markup=False)
        yield Static(
            "Недоступные в этом проекте команды не показываются",
            id="availability-hint",
            classes="wide-only",
        )

    def compose_content(self) -> ComposeResult:
        self._language = getattr(self.app, "language", "ru")
        with VerticalScroll(id="harness-page"):
            yield Static("Harness", id="harness-title")
            yield Static(
                "Команды харнесса и обслуживание. У каждой команды виден CLI.",
                id="harness-subtitle",
            )
            with SectionCard(title="Установка"):
                yield KpiGrid([], id="harness-tiles")
                yield Static("", id="harness-state", classes="no-i18n", markup=False)
                yield Static("", id="harness-usage", classes="no-i18n", markup=False)
            with Fold(
                title="Обслуживание", id="maintenance-fold", collapsed=self.narrow
            ):
                with VerticalScroll(id="maintenance-scroll"):
                    yield Static(
                        "…", id="maintenance-summary", classes="no-i18n", markup=False
                    )
                    with Horizontal(id="maintenance-actions"):
                        yield Button("План", id="maintenance-plan", compact=True)
                        yield Button(
                            "Очистить…",
                            id="maintenance-clean",
                            compact=True,
                            disabled=True,
                        )
                        yield Button(
                            icons.REFRESH, id="maintenance-refresh", compact=True
                        )
                    with Vertical(id="maintenance-worktrees"):
                        yield Static("Worktree: …", markup=False)
            with Grid(id="command-body"):
                with SectionCard(title="Команды", id="command-list"):
                    with Horizontal(id="command-filters"):
                        yield Button(
                            "Все", id="filter-all", compact=True, classes="-on"
                        )
                        yield Button(
                            f"{icons.STATUS_ICONS['ok']} обратимые",
                            id="filter-reversible",
                            compact=True,
                        )
                        yield Button(
                            f"{icons.STATUS_ICONS['warn']} с подтверждением",
                            id="filter-confirmation",
                            compact=True,
                        )
                    children = self._menu_children()
                    first = next((i for i, item in enumerate(children) if item.name), 0)
                    yield HarnessCommandList(
                        *children, id="command-menu", initial_index=first
                    )
                with Fold(
                    title="Описание выбранной команды",
                    id="detail-fold",
                    collapsed=self.narrow,
                ):
                    with VerticalScroll(id="command-detail-scroll"):
                        yield Static(
                            "", id="command-detail", classes="no-i18n", markup=False
                        )
                        yield Static(
                            "", id="command-risk", classes="no-i18n", markup=False
                        )
                        yield Static(
                            "", id="command-cli", classes="no-i18n", markup=False
                        )
                        yield Static("y — копировать CLI", id="copy-hint")
                    with Horizontal(id="command-actions"):
                        yield Button("Запустить", id="command-run", variant="primary")
                        yield Button("Копировать CLI", id="command-copy")
            yield Static("", id="run-feedback", markup=False, classes="no-i18n")
            yield Static("", id="run-status", markup=False, classes="no-i18n")
            with Fold(
                title="Вывод", summary="пока пусто", collapsed=True, id="output-fold"
            ):
                with VerticalScroll(id="command-output-scroll"):
                    yield Static(
                        "", id="command-output", markup=False, classes="no-i18n"
                    )
                yield Button("Повторить", id="command-retry", compact=True)

    def _filtered_entries(self) -> list[CatalogEntry]:
        return [
            entry
            for entry in sorted(
                self._entries.values(), key=lambda entry: _group_rank(entry.key)
            )
            if self._filter == "all"
            or (self._filter == "confirmation") == entry.needs_confirmation
        ]

    def menu_items(self) -> Sequence[tuple[str, str]]:
        return [
            (entry.key, i18n.tr(self._language, entry.title))
            for entry in self._filtered_entries()
        ]

    def menu_group(self, key: str) -> str:
        return _GROUPS.get(key, _OTHER_GROUP)

    def _risk_color(self, entry: CatalogEntry) -> str:
        return brand.STATUS_COLORS[
            "ok"
            if not entry.needs_confirmation
            else "fail"
            if entry.reversibility is Reversibility.DELETES_LOCAL_DATA
            else "warn"
        ]

    def _risk_label(self, entry: CatalogEntry) -> str:
        label = self._t(REVERSIBILITY_LABELS[entry.reversibility])
        return label.split(" ", 1)[0] if self.narrow else label

    def _menu_children(self) -> list[ListItem]:
        entries = self._filtered_entries()
        children: list[ListItem] = []
        self._headings = {}
        for group in _GROUP_ORDER:
            members = [
                entry for entry in entries if self.menu_group(entry.key) == group
            ]
            if not members:
                continue
            heading_id = f"group-{_GROUP_ORDER.index(group)}"
            self._headings[heading_id] = group
            opened = group in self._open_groups
            counts = Counter(
                icons.restyle_text(REVERSIBILITY_LABELS[entry.reversibility]).split(
                    " ", 1
                )[0]
                for entry in members
            )
            summary = "  ".join(f"{symbol} {count}" for symbol, count in counts.items())
            heading = f"{'▾' if opened else '▸'} {i18n.group_title(self._language, group)} · {len(members)}"
            if not opened:
                heading += "   " + summary
            children.append(
                ListItem(
                    Static(heading, classes="group-title no-i18n", markup=False),
                    id=heading_id,
                )
            )
            if opened:
                for entry in members:
                    children.append(
                        ListItem(
                            Horizontal(
                                Static(
                                    i18n.tr(self._language, entry.title),
                                    classes="command-label no-i18n",
                                    markup=False,
                                ),
                                Static(
                                    Text(
                                        self._risk_label(entry),
                                        style=self._risk_color(entry),
                                    ),
                                    classes="command-risk no-i18n",
                                    markup=False,
                                ),
                            ),
                            name=entry.key,
                        )
                    )
        if not entries:
            children.append(
                ListItem(
                    Static(self._t("Нет доступных команд"), markup=False), disabled=True
                )
            )
        return children

    async def _rebuild_menu(
        self, selected: str | None = None, heading: str | None = None
    ) -> None:
        async with self._menu_lock:
            await self._replace_menu(selected, heading)

    async def _replace_menu(
        self, selected: str | None, heading: str | None = None
    ) -> None:
        self._rebuilding = True
        menu = self.query_one("#command-menu", ListView)
        await menu.clear()
        await menu.extend(self._menu_children())
        rows = list(menu.children)
        menu.index = next(
            (
                i
                for i, row in enumerate(rows)
                if (heading is not None and row.id == heading)
                or (heading is None and row.name == selected and selected is not None)
            ),
            next((i for i, row in enumerate(rows) if row.name), 0),
        )
        self._rebuilding = False
        item = menu.highlighted_child
        self._select_item(item)
        self._paint_menu_title()

    def select_command(self, key: str) -> None:
        """Reveal a command for direct navigation, keeping admission separate from selection."""
        if key not in {entry.key for entry in self._filtered_entries()}:
            return
        group = self.menu_group(key)
        if group not in self._open_groups:
            self._open_groups.add(group)
            self.run_worker(self._rebuild_menu(key), group="harness-menu")
        else:
            menu = self.query_one("#command-menu", ListView)
            menu.index = next(
                i for i, row in enumerate(menu.children) if row.name == key
            )

    def _paint_menu_title(self) -> None:
        self.query_one("#command-list", SectionCard).set_note(
            str(len(self._filtered_entries()))
        )
        self.query_one("#detail-fold", Fold).set_card_head(
            "" if self.narrow else i18n.tr(self._language, "Описание")
        )

    def _paint_state(self) -> None:
        facts = self._facts
        if facts is None:
            ru = self._language != "en"
            if self._facts_error:
                line = (
                    f"{icons.STATUS_ICONS['fail']} Состояние харнесса недоступно: "
                    if ru
                    else f"{icons.STATUS_ICONS['fail']} Harness state unavailable: "
                ) + self._facts_error
            else:
                line = (
                    icons.loading("Состояние харнесса загружается…")
                    if ru
                    else icons.loading("Loading the Harness state…")
                )
            self.query_one("#harness-state", Static).update(
                Text(
                    line, style=brand.PALETTE["error" if self._facts_error else "muted"]
                )
            )
            self.query_one("#harness-state").tooltip = None
            self.query_one("#harness-usage", Static).update("")
            return
        state, version, view = facts.state, facts.package_version, facts.ledger
        fields = console_stats.harness_summary_fields(state, version)
        text = Text()
        if self.narrow:
            if state.installed:
                fields = [
                    field
                    for field in fields
                    if field[0] in ("Версия", "Состав", "Оркестрация")
                ]
            else:
                fields = [
                    (
                        "",
                        f"{icons.STATUS_ICONS['skipped']} Харнесс не установлен: нет читаемого lock",
                    )
                ]
        for index, (label, value) in enumerate(fields):
            if index:
                text.append(" · ")
            text.append(
                (self._t(label) + " ") if label else "", style=brand.PALETTE["muted"]
            )
            text.append(self._t(value), style="bold")
        drift_labels = {
            "loading": icons.loading("дрейф: проверяется…"),
            "clean": f"{icons.STATUS_ICONS['ok']} дрейфа нет",
            "drift": f"{icons.STATUS_ICONS['warn']} дрейф есть",
            "missing": f"{icons.STATUS_ICONS['skipped']} дрейф: нет lock",
        }
        drift = drift_labels.get(
            facts.drift, f"{icons.STATUS_ICONS['skipped']} дрейф неизвестен"
        )
        text.append(
            " · " + self._t(drift),
            style=brand.STATUS_COLORS["ok" if facts.drift == "clean" else "warn"],
        )
        tiles = [
            (self._t(label), self._t(value), "", "") for label, value in fields if label
        ]
        tiles.append(
            (
                self._t("Дрейф"),
                self._t(
                    {
                        "clean": f"{icons.STATUS_ICONS['ok']} нет",
                        "drift": f"{icons.STATUS_ICONS['warn']} есть",
                        "missing": f"{icons.STATUS_ICONS['skipped']} нет lock",
                    }.get(facts.drift, f"{icons.STATUS_ICONS['skipped']} неизвестен")
                ),
                "",
                "" if facts.drift == "clean" else "warning",
            )
        )
        show_tiles = not self.narrow and state.installed
        self.query_one("#harness-tiles", KpiGrid).display = show_tiles
        self.query_one("#harness-state").display = not show_tiles
        if show_tiles:
            self.call_later(self.query_one("#harness-tiles", KpiGrid).set_tiles, tiles)
        self.query_one("#harness-state", Static).update(text)
        self.query_one("#harness-state").tooltip = self._t(
            console_stats.harness_state_text(state, version)
        )
        usage = console_stats.usage_text(view)
        if self.narrow:
            if view.unavailable:
                usage = f"{icons.STATUS_ICONS['skipped']} Ledger: " + self._t(
                    view.unavailable
                )
            else:
                stats = console_stats.pipeline_stats(view)
                usage = self._t(
                    f"Конвейер: запусков {stats.batches} · тикетов {stats.tickets} · dispatch {sum(stats.dispatches_by_role.values())} · отчётов {sum(stats.reports_by_outcome.values())}"
                )
        elif view.unavailable:
            usage = f"{icons.STATUS_ICONS['skipped']} " + usage
        badges = Text(self._t(usage))
        if not view.unavailable:
            for match in re.finditer(r"\b\d+\b", badges.plain):
                badges.stylize(
                    f"bold on {brand.PALETTE['panel']}", match.start(), match.end()
                )
        self.query_one("#harness-usage", Static).update(badges)

    def _load_maintenance(self, *, force: bool = True) -> None:
        """Read the maintenance facts from the server; `force` rebuilds them there (refresh and
        after a command), the first read may come from its short cache."""
        self._maintenance_epoch += 1
        epoch = self._maintenance_epoch
        self._maintenance = None
        self._maintenance_error = ""
        self._paint_maintenance_summary()

        def load() -> None:
            try:
                view, error = self._client.harness_maintenance(force=force)
            except Exception as exc:
                view, error = None, str(exc) or type(exc).__name__
            if view is None and not error:
                error = "maintenance facts unavailable"

            def apply() -> None:
                if epoch != self._maintenance_epoch or not self.is_mounted:
                    return
                self._maintenance, self._maintenance_error = view, error
                self._paint_maintenance_summary()
                self.run_worker(
                    self._paint_worktrees(), group="maintenance-paint", exclusive=True
                )

            call_from_worker(self, apply)

        self.run_worker(load, thread=True, group="maintenance-load")

    def _paint_maintenance_summary(self) -> None:
        if not self.query("#maintenance-summary"):
            return
        language = self._language
        view = self._maintenance
        if self._maintenance_error:
            text = (
                "Ошибка плана очистки: " if language == "ru" else "Cleanup plan error: "
            ) + self._maintenance_error
        elif view is None:
            text = (
                icons.loading("Статистика считается…")
                if language == "ru"
                else icons.loading("Calculating statistics…")
            )
        else:
            # Full paths and skip reasons stay in the confirmation and tooltip.
            summary = view.soft
            text = "\n".join(
                line
                for line in summary_text(summary, language).splitlines()
                if not line.startswith("○ ")
            )
            extra = max(0, view.hard.total.bytes - summary.total.bytes)
            text += (
                "\nЖёсткий режим: +" if language == "ru" else "\nHard mode: +"
            ) + format_size(extra)
            self.query_one("#maintenance-summary").tooltip = icons.restyle_text(
                summary_text(summary, language)
            )
        heading = "Временные файлы" if language == "ru" else "Temporary files"
        self.query_one("#maintenance-summary", Static).update(heading + "\n" + text)
        refresh = self.query_one("#maintenance-refresh", Button)
        loading = view is None and not self._maintenance_error
        refresh.disabled = loading
        refresh.label = icons.LOADING if loading else icons.REFRESH
        self.query_one("#maintenance-clean", Button).disabled = (
            view is None or not view.soft.plan["remove"] or harness_runs(self).busy
        )
        self.query_one("#maintenance-plan", Button).disabled = view is None
        self.query_one("#maintenance-fold", Fold).title = (
            "Обслуживание" if language == "ru" else "Maintenance"
        )
        self.query_one("#maintenance-plan", Button).label = (
            "План" if language == "ru" else "Plan"
        )
        self.query_one("#maintenance-clean", Button).label = (
            "Очистить…" if language == "ru" else "Clean…"
        )

    async def _paint_worktrees(self) -> None:
        container = self.query_one("#maintenance-worktrees", Vertical)
        await container.remove_children()
        self._tree_paths.clear()
        view = self._maintenance
        if view is None:
            await container.mount(Static("Worktree: …", markup=False))
        elif view.worktree_error:
            await container.mount(
                Static(reason_text(view.worktree_error, self._language), markup=False)
            )
        elif not view.worktrees:
            await container.mount(Static("Worktree: 0", markup=False))
        else:
            available = sum(fact.removable for fact in view.worktrees)
            await container.mount(
                Static(
                    f"Worktree: {len(view.worktrees)} · "
                    + ("можно удалить" if self._language == "ru" else "can remove")
                    + f": {available}",
                    markup=False,
                )
            )
            for index, fact in enumerate(view.worktrees):
                self._tree_paths[f"tree-remove-{index}"] = fact.path
                size = view.tree_sizes.get(fact.path)
                label = f"{fact.path.name} · dirty: {fact.dirty if fact.dirty is not None else '?'} · {format_size(size.bytes) if size else '?'} · {reason_text(fact.reason, self._language)}"
                row = Horizontal(
                    Static(label, classes="worktree-label", markup=False),
                    Button(
                        "Удалить…" if self._language == "ru" else "Remove…",
                        id=f"tree-remove-{index}",
                        compact=True,
                    ),
                    classes="worktree-row",
                )
                row.tooltip = (
                    str(fact.path) + "\n" + reason_text(fact.reason, self._language)
                )
                await container.mount(row)

    def sync_language(self) -> None:
        ConsoleShell.sync_language(self)
        language = getattr(self.app, "language", "ru")
        changed = language != self._language
        self._language = language
        self._paint_state()
        self._paint_menu_title()
        self._paint_maintenance_summary()
        if changed:
            self.run_worker(self._paint_worktrees(), group="maintenance-paint")
        if changed:
            self.run_worker(
                self._rebuild_menu(self._selected_key),
                group="harness-menu",
            )
        self._paint_detail()
        self._sync_run()

    def menu_detail(self, key: str) -> Text:
        entry = self._entries[key]
        text = Text()
        text.append(i18n.tr(self._language, entry.title), style="bold")
        if entry.inputs:
            text.append("\n" + self._t("Параметры:") + " " + ", ".join(entry.inputs))
        return text

    @on(ListView.Highlighted, "#command-menu")
    def _show_detail(self, event: ListView.Highlighted) -> None:
        if not self._rebuilding:
            self._select_item(event.item)

    def _select_item(self, item: ListItem | None) -> None:
        if item is not None and item.name in self._entries:
            if self._selected_key != item.name:
                self._detail_ready = None
                if self.narrow:
                    self.query_one("#detail-fold", Fold).collapsed = True
            self._selected_key = item.name
            self._paint_detail()
        elif not self._filtered_entries():
            self._selected_key = None
            self._paint_detail()

    def _paint_detail(self) -> None:
        key = self._selected_key
        # Without a selected command the risk and CLI frames and the actions have nothing to show.
        for widget_id in (
            "command-risk",
            "command-cli",
            "copy-hint",
            "command-actions",
        ):
            self.query_one(f"#{widget_id}").display = key is not None
        if key is None:
            self.query_one("#command-detail", Static).update(
                self._t("Выберите команду в группе слева — Enter раскрывает группу.")
            )
            for widget_id in ("command-risk", "command-cli"):
                self.query_one(f"#{widget_id}", Static).update("")
            self.query_one("#command-run", Button).disabled = True
            return
        entry = self._entries[key]
        self.query_one("#command-run", Button).disabled = False
        self.query_one("#command-detail", Static).update(self.menu_detail(key))
        risk = REVERSIBILITY_LABELS[entry.reversibility]
        reason = ""
        if entry.needs_confirmation:
            reason = (
                CONFIRMATION_REASONS[entry.reversibility]
                + "\nПеред запуском откроется форма подтверждения."
            )
            if entry.typed_confirmation:
                reason += f"\nПотребуется ввести {entry.typed_confirmation}"
        risk_widget = self.query_one("#command-risk", Static)
        risk_widget.set_class(not entry.needs_confirmation, "-safe")
        risk_widget.set_class(
            entry.reversibility is Reversibility.DELETES_LOCAL_DATA, "-deletes"
        )
        risk_widget.update(
            Text(
                self._t(risk + ("\n" + reason if reason else "")),
                style=self._risk_color(entry),
            )
        )
        self.query_one("#command-cli", Static).update("$ " + entry.cli_line(self.repo))
        self.query_one("#detail-fold", Fold).set_summary(icons.restyle_text(risk))
        self._update_enter_hint()

    def _update_enter_hint(self) -> None:
        menu = self.query_one("#command-menu", HarnessCommandList)
        description = (
            "Описание"
            if self.narrow and self._detail_ready != self._selected_key
            else "Запустить"
        )
        menu._bindings.key_to_bindings["enter"] = [
            Binding("enter", "select_cursor", i18n.tr(self._language, description))
        ]
        menu._bindings.key_to_bindings["up"] = [
            Binding("up", "cursor_up", self._t("Выбор"), key_display="↑↓")
        ]
        self._bindings.key_to_bindings["y"] = [
            Binding(
                "y", "copy_cli", "CLI" if self.narrow else self._t("Копировать CLI")
            )
        ]
        self.refresh_bindings()

    def on_resize(self, event: events.Resize) -> None:
        if (
            self.is_mounted
            and self.query("#detail-fold")
            and self._last_narrow != self.narrow
        ):
            self._last_narrow = self.narrow
            self._paint_menu_title()
            self.query_one("#detail-fold", Fold).collapsed = (
                self.narrow and self._detail_ready is None
            )
            self.run_worker(
                self._rebuild_menu(self._selected_key),
                group="harness-menu",
            )

    @on(Collapsible.Expanded, "#detail-fold")
    def _expanded_detail(self) -> None:
        self._detail_ready = self._selected_key
        self._update_enter_hint()
        self.call_after_refresh(self._scroll_selection)

    def _scroll_selection(self) -> None:
        item = self.query_one("#command-menu", ListView).highlighted_child
        if item is not None:
            item.scroll_visible(animate=False, immediate=True)

    @on(Collapsible.Collapsed, "#detail-fold")
    def _collapsed_detail(self) -> None:
        self._detail_ready = None
        self._update_enter_hint()

    def action_copy_cli(self) -> None:
        if self._selected_key is not None:
            self.app.copy_to_clipboard(self.menu_cli_line(self._selected_key))
            self.notify(self._t("Команда скопирована"))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        key = event.button.id or ""
        if key.startswith("tree-remove-"):
            event.stop()
            path = self._tree_paths.get(key)
            if path is not None:
                self.open_command(
                    "worktree-remove",
                    {"worktree": str(path)},
                )
        elif key == "maintenance-refresh":
            event.stop()
            self._load_maintenance()
        elif key in ("maintenance-plan", "maintenance-clean"):
            event.stop()
            self.open_command(
                "cleanup" if key == "maintenance-plan" else "cleanup-apply"
            )
        elif key.startswith("filter-"):
            event.stop()
            self._filter = key.removeprefix("filter-")
            for button in self.query("#command-filters Button"):
                button.set_class(button.id == key, "-on")
            entries = self._filtered_entries()
            selected = (
                self._selected_key
                if any(entry.key == self._selected_key for entry in entries)
                else entries[0].key
                if entries
                else None
            )
            if selected and selected == self._selected_key:
                self._open_groups.add(self.menu_group(selected))
            self.run_worker(self._rebuild_menu(selected), group="harness-menu")
        elif key == "command-run" and self._selected_key:
            event.stop()
            self.open_command(self._selected_key)
        elif key == "command-copy":
            event.stop()
            self.action_copy_cli()
        elif key == "command-retry":
            event.stop()
            run = harness_runs(self).current
            if run is not None:
                self.open_command(run.key)

    def menu_cli_line(self, key: str) -> str:
        return self._entries[key].cli_line(self.repo)

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id == self.IDS.menu:
            await ConsoleShell.on_list_view_selected(self, event)
        elif event.list_view.id == "command-menu":
            event.stop()
            if event.item.id in self._headings:
                self._open_groups ^= {self._headings[event.item.id]}
                await self._rebuild_menu(self._selected_key, event.item.id)

    async def on_harness_command_list_activate(
        self, event: HarnessCommandList.Activate
    ) -> None:
        event.stop()
        if event.item.id in self._headings:
            self._open_groups ^= {self._headings[event.item.id]}
            await self._rebuild_menu(self._selected_key, event.item.id)
        elif event.item.name is not None:
            if self._refuse_busy():
                return
            if self.narrow and (
                self._detail_ready != event.item.name
                or self.query_one("#detail-fold", Fold).collapsed
            ):
                self._detail_ready = event.item.name
                self.query_one("#detail-fold", Fold).collapsed = False
                self._update_enter_hint()
                return
            self.open_command(event.item.name)

    def open_command(self, key: str, values: Mapping[str, str] | None = None) -> None:
        """Open a catalog command through its usual parameter and confirmation flow."""
        if self._refuse_busy():
            return
        entry = self._entries.get(key)
        if entry is None or not entry.available(self.repo):
            message = self._t("Команда недоступна для выбранного проекта")
            self.query_one("#run-feedback", Static).update(message)
            self.query_one("#run-feedback").display = True
            self.notify(message, severity="warning")
            return
        if not entry.needs_confirmation and not entry.inputs:
            self._run(entry, {})
            return

        def on_form_closed(values: "dict[str, str] | None") -> None:
            """Коллбэк закрытия модальной формы параметров с запуском команды при подтверждении."""
            if values is not None and self.is_mounted and self.app.screen is self:
                self._run(entry, values)

        self.app.push_screen(
            CommandFormScreen(entry, self.repo, client=self._client, values=values),
            on_form_closed,
        )

    def _run(self, entry: CatalogEntry, values: Mapping[str, str]) -> None:
        """Запускает команду каталога как job сервера консоли; `argv` — только для экрана."""
        argv = process_argv(
            entry.cli_argv(self.repo, values),
            self.repo,
            dev_environment=entry.dev_environment,
        )
        if "__plan_digest" in values:
            argv.extend(["--plan-digest", values["__plan_digest"]])
        state = harness_runs(self)
        run = state.reserve(entry.key, entry.cli_line(self.repo, values), argv, values)
        if run is None:
            self._refuse_busy()
            return
        self._owned_run = run
        self.query_one("#run-feedback", Static).update("")
        self.query_one("#run-feedback").display = False
        if self.narrow:
            self.query_one("#detail-fold", Fold).collapsed = True
        self._sync_run()
        runner = ServerJobRunner(self._client, entry, values)
        self.run_worker(
            lambda: state.execute(run, runner, self.repo),
            thread=True,
            group="harness-command",
        )

    def _refuse_busy(self) -> bool:
        if not harness_runs(self).busy:
            return False
        message = i18n.tr(self._language, "Дождитесь окончания команды Harness")
        self.query_one("#run-feedback", Static).update(message)
        self.query_one("#run-feedback").display = True
        self.notify(message, severity="warning")
        return True

    def on_mount(self) -> None:
        self._paint_state()
        self._paint_menu_title()
        self._load_maintenance(force=False)
        self.query_one("#command-retry").display = False
        self.query_one("#run-status").display = False
        self.query_one("#run-feedback").display = False
        self.set_interval(0.1, self._sync_run)
        self._sync_run()
        self._facts_epoch += 1
        epoch = self._facts_epoch

        def load() -> None:
            facts: HarnessFacts | None = None
            error = ""
            try:
                facts = self._client.harness()
            except Exception as exc:
                error = str(exc) or type(exc).__name__

            def apply() -> None:
                if epoch == self._facts_epoch and self.is_mounted:
                    self._facts, self._facts_error = facts, error
                    self._paint_state()

            call_from_worker(self, apply)

        self.run_worker(load, thread=True, group="harness-facts")

    def on_screen_resume(self) -> None:
        self._receiving = True
        self.sync_language()
        self._sync_run()

    def on_screen_suspend(self) -> None:
        self._receiving = False
        if self._owned_run is not None:
            harness_runs(self).abandon_pending(self._owned_run)

    def on_unmount(self) -> None:
        self._facts_epoch += 1
        self._maintenance_epoch += 1
        self._receiving = False
        if self._owned_run is not None:
            harness_runs(self).abandon_pending(self._owned_run)
        # Cancel only this screen's workers, never other application workers.
        self.workers.cancel_node(self)

    def _sync_run(self) -> None:
        if not self.is_mounted or not self._receiving or self.app.screen is not self:
            return
        run = harness_runs(self).current
        if run is None:
            return
        signature = (run.token, run.phase, self._language, run.revision)
        if self._rendered_run == signature:
            return
        scroll = self.query_one("#command-output-scroll", VerticalScroll)
        follow = (
            self._rendered_run is None
            or self._rendered_run[0] != run.token
            or scroll.scroll_y >= scroll.max_scroll_y - 1
        )
        self._rendered_run = signature
        if run.phase in ("pending", "running"):
            status = f"{icons.STATUS_KIND_ICONS['running']} " + i18n.tr(
                self._language, "Выполняется…"
            )
            output = f"$ {run.cli_line}\n{run.output}"
        elif run.phase == "cancelled":
            return
        else:
            status = (
                (
                    f"{icons.STATUS_ICONS['fail']} "
                    + i18n.tr_text(self._language, run.error)
                )
                if run.error
                else f"{icons.STATUS_ICONS['ok'] if run.returncode == 0 else icons.STATUS_ICONS['fail']} exit {run.returncode}"
            )
            output = (
                f"$ {run.cli_line}\n{run.output}{run.error}"
                if run.error
                else render_result(
                    run.cli_line,
                    CompletedProcess(
                        run.argv, run.returncode or 0, run.stdout, run.stderr
                    ),
                    full=True,
                )
            )
        color = brand.STATUS_COLORS[
            "warn"
            if run.phase in ("pending", "running")
            else "ok"
            if run.returncode == 0 and not run.error
            else "fail"
        ]
        self.query_one("#run-status").display = True
        self.query_one("#run-status", Static).update(Text(status, style=color))
        fold = self.query_one("#output-fold", Fold)
        fold.set_summary(status)
        fold.collapsed = False
        self.query_one("#command-retry").display = run.phase == "completed" and (
            bool(run.error) or run.returncode != 0
        )
        self._show(output)
        if follow:
            self.call_after_refresh(self._follow_output, run.token)
        if run.phase == "completed" and run.token != self._refresh_after_run:
            self._refresh_after_run = run.token
            self._load_maintenance()

    def _follow_output(self, token: int) -> None:
        run = harness_runs(self).current
        if (
            self.is_mounted
            and self._receiving
            and self.app.screen is self
            and run is not None
            and run.token == token
        ):
            self.query_one("#command-output-scroll", VerticalScroll).scroll_end(
                animate=False, immediate=True
            )
