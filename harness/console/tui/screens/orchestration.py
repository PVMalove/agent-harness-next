"""Раздел Orchestration: команды координатора из `harness.console.kernel.coordinator_catalog.COORDINATOR_COMMANDS`,
сгруппированные по группам `group` (batch, decide, packet, dispatch, qa, risk, context-package, ledger).
Каждая команда открывает модальный экран `CoordinatorCommandFormScreen`, запрашивающий аргументы,
поясняющий причины подтверждения для терминальных действий и валидирующий обязательные поля
(и ограничения choices=) перед выполнением. Отмена формы ничего не выполняет.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Callable, Mapping, Sequence

from rich.table import Table
from rich.text import Text

from harness.orchestration.ledger.lifecycle import JsonObject
from textual import on
from textual.binding import Binding
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button,
    Checkbox,
    Input,
    ListItem,
    ListView,
    Static,
    TabbedContent,
    TabPane,
    TextArea,
)

from ...kernel import brand, i18n
from .. import icons
from .. import ledger_lock
from ...kernel import reports as console_reports
from ...kernel.batch_history import History, HistoryBatch, progress_line
from .. import stats as console_stats
from ...kernel.coordinator_catalog import (
    COORDINATOR_COMMANDS,
    CoordinatorCommand,
    process_argv,
)
from ...kernel.runner import CommandRunner, capturing_runner
from ..client import (
    ConsoleClientError,
    LockUnavailable,
    OrchestrationView,
    ScreenClient,
)
from ..shell import (
    SHELL_CSS,
    ConsoleShell,
    ElidedPath,
    SectionCard,
    SeparatorWrap,
)
from ..widgets import CheckBox, KpiGrid
from .commands import (
    CommandForm,
    CommandMenuScreen,
    call_from_worker,
    describe_command,
)

_GROUP_TITLES = {
    "batch": "Batch",
    "decide": "Решения",
    "packet": "Решения",
    "dispatch": "Dispatch",
    "qa": "QA",
    "risk": "Риск",
    "context-package": "Context Package",
    "ledger": "Ledger",
}
_GROUP_ORDER = list(dict.fromkeys(_GROUP_TITLES.values()))


def _group_title(group: str) -> str:
    return _GROUP_TITLES.get(group, group)


class CoordinatorCommandFormScreen(CommandForm):
    """Модальная форма параметров для подкоманд координатора с поддержкой списков и флагов."""

    def __init__(self, entry: CoordinatorCommand, repo: Path) -> None:
        """Инициализирует форму параметров команды координатора для репозитория."""
        super().__init__()
        self.entry = entry
        self.repo = repo

    def compose(self) -> ComposeResult:
        """Формирует структуру полей ввода формы на основе метаданных команды координатора."""
        entry = self.entry
        with Vertical(id="command-form"):
            with VerticalScroll(id="command-form-body"):
                yield from self.form_header(
                    entry.title, entry.cli_line(self.repo), entry.reversibility
                )
                for field in entry.fields:
                    if not field.takes_value:
                        yield CheckBox(field.flag, id=f"input-{field.dest}")
                        continue
                    label = (
                        field.flag
                        if not field.choices
                        else f"{field.flag} ({'/'.join(field.choices)})"
                    )
                    yield Static(label, classes="field-label")
                    if field.repeatable:
                        yield TextArea(id=f"input-{field.dest}")
                    else:
                        yield Input(value=field.default or "", id=f"input-{field.dest}")
            # Outside the scrolling body: Run and the error stay visible however long the form is.
            yield from self.form_buttons(entry.reversibility)

    def _submit(self) -> None:
        """Считывает значения полей формы, проверяет обязательные поля и допустимость значений."""
        values: dict[str, str] = {}
        missing: list[str] = []
        invalid: list[str] = []
        for field in self.entry.fields:
            if not field.takes_value:
                checked = self.query_one(f"#input-{field.dest}", Checkbox).value
                values[field.dest] = "1" if checked else ""
            elif field.repeatable:
                raw = self.query_one(f"#input-{field.dest}", TextArea).text
                lines = [line.strip() for line in raw.splitlines() if line.strip()]
                if field.required and not lines:
                    missing.append(field.flag)
                values[field.dest] = "\n".join(lines)
            else:
                raw = self.query_one(f"#input-{field.dest}", Input).value.strip()
                if field.required and not raw:
                    missing.append(field.flag)
                elif raw and field.choices is not None and raw not in field.choices:
                    invalid.append(field.flag)
                values[field.dest] = raw
        if missing:
            self._error(f"Заполните: {', '.join(missing)}")
        elif invalid:
            self._error(f"Недопустимое значение: {', '.join(invalid)}")
        else:
            self.dismiss(values)


SERVER_UNAVAILABLE = "Сервер консоли не отдал данные оркестрации"
LOADING = icons.loading("Загрузка данных оркестрации…")


def _analytics_table(rows: Sequence[tuple[str, str]]) -> Table:
    """Label and value rows: the label muted, a gap of two columns before the value."""
    table = Table.grid(expand=True, padding=(0, 2))
    table.add_column(no_wrap=True, style=brand.PALETTE["muted"])
    table.add_column(ratio=1, overflow="fold")
    for label, value in rows:
        table.add_row(label, SeparatorWrap(value))
    return table


_ANALYTICS_TABS = (
    ("flow", "Поток работ"),
    ("quality", "Качество"),
    ("runtime", "Runtime"),
    ("gates", "Гейты"),
)


class OrchestrationOverview(Vertical):
    """The panels of the Orchestration screen, rebuilt once the snapshot arrives."""

    DEFAULT_CSS = "OrchestrationOverview { height: auto; }"

    def __init__(self, parts: Callable[[], ComposeResult]) -> None:
        super().__init__()
        self._parts = parts

    def compose(self) -> ComposeResult:
        yield from self._parts()


if TYPE_CHECKING:
    from .worker_observation import WorkerObservationScreen


def history_filter_items(history: History) -> list[tuple[str, str]]:
    """(key, label) for the state filter over every batch of `batch list`, "all" first."""
    counts = history.state_counts()
    items = [(console_stats.ALL_STATES, f"все ({len(history.batches)})")]
    known = console_stats.BATCH_STATES
    states = list(known) + sorted(state for state in counts if state not in known)
    items.extend(
        (
            state,
            f"{console_stats.STATE_LABELS.get(state, state)} ({counts.get(state, 0)})",
        )
        for state in states
    )
    return items


def history_rows(history: History, state: str) -> tuple[HistoryBatch, ...]:
    """The batches of one state, newest first; `ALL_STATES` gives every batch."""
    if state == console_stats.ALL_STATES:
        return history.batches
    return history.in_state(state)


def history_batch_label(batch: HistoryBatch) -> str:
    """The ticket, state and start, the batch id and, under it, the coordinator's progress bar."""
    state = console_stats.STATE_LABELS.get(batch.state, batch.state)
    moment = console_stats.short_time(batch.created_at) or "дата неизвестна"
    label = f"{batch.ticket} · {state} · {moment}\n  {batch.batch_id}"
    progress = progress_line(batch)
    return f"{label}\n  {progress}" if progress else label


def batch_activity(repo: Path, batch_id: str) -> "WorkerObservationScreen":
    """Agent activity scoped to one batch: what Enter on a batch of the history opens."""
    from .worker_observation import WorkerObservationScreen

    return WorkerObservationScreen(repo, batch=batch_id)


def read_orchestration(client: ScreenClient) -> OrchestrationView:
    """The Orchestration screen's ledger and lock state from the console server; a client
    failure is the view's unavailable text and the lock's error, never an exception."""
    try:
        return client.orchestration()
    except ConsoleClientError as exc:
        return OrchestrationView(
            console_reports.LedgerView(unavailable=f"{SERVER_UNAVAILABLE}: {exc}"),
            None,
            str(exc),
        )


def first_lock(found: OrchestrationView) -> JsonObject:
    """The lock state the Orchestration snapshot carried; its error raises `LockUnavailable`."""
    if found.lock is None:
        raise LockUnavailable(found.lock_error or "состояние не сообщается")
    return found.lock


def lock_panel(state: str, text: str) -> Text:
    """The lock in one compact paragraph (#1388): its first line with the state's icon and colour
    (free, held, not read), then the details muted after it on the same line, wrapping only when
    the panel is narrow."""
    head, _, rest = text.partition("\n")
    panel = Text()
    panel.append(
        f"{icons.STATUS_ICONS[state]} {head}",
        style=f"bold {brand.STATUS_COLORS[state]}",
    )
    details = [line.strip() for line in rest.split("\n") if line.strip()]
    if details:
        panel.append(" · " + " · ".join(details), style=brand.PALETTE["muted"])
    return panel


def stats_line(view: console_reports.LedgerView, language: str) -> Table | Text:
    """The pipeline statistics as aligned pairs (#1388): two facts a row, each a muted label in its
    own column and its value beside it, so the eye finds a number without reading a paragraph; the
    reason when the ledger gives none."""
    if view.unavailable:
        return Text(
            i18n.tr_text(language, view.unavailable), style=brand.PALETTE["muted"]
        )
    stats = console_stats.pipeline_stats(view)
    fields = console_stats.pipeline_stats_fields(stats)
    if not fields:
        return Text(
            i18n.tr_text(language, console_stats.pipeline_stats_text(stats)),
            style=brand.PALETTE["muted"],
        )
    grid = Table.grid(padding=(0, 2), expand=True)
    for _ in range(2):
        grid.add_column(style=brand.PALETTE["muted"], no_wrap=True)
        grid.add_column(style=brand.PALETTE["foreground"], ratio=1)
    cells = [
        cell
        for label, value in fields
        for cell in (i18n.tr(language, label), i18n.tr_text(language, value))
    ]
    for index in range(0, len(cells), 4):
        row = cells[index : index + 4]
        grid.add_row(*row, *("" for _ in range(4 - len(row))))
    return grid


# A batch state as its icon and tone in the history, as «Ход работы» marks a session (#1388).
_BATCH_LOOK: dict[str, tuple[str, str]] = {
    "active": ("▶", brand.STATUS_COLORS["ok"]),
    "awaiting-approval": ("◆", brand.STATUS_COLORS["warn"]),
    "planned": ("○", brand.PALETTE["muted"]),
    "blocked": ("■", brand.STATUS_COLORS["fail"]),
    "failed": ("✖", brand.STATUS_COLORS["fail"]),
    "completed": ("●", brand.STATUS_COLORS["ok"]),
    "not-required": ("○", brand.PALETTE["muted"]),
    "abandoned": ("×", brand.PALETTE["muted"]),
}
# The width of the state column of a history row: «ждёт подтверждения», the longest label.
STATE_WIDTH = 18


def history_batch_row(batch: HistoryBatch, language: str = "ru") -> Text:
    """One line per batch (#1388): the state icon, the ticket, the state, the start without the
    year, the short batch and the role progress, in aligned columns; a narrow list cuts the line
    instead of wrapping it."""
    from .worker_observation import short_batch, short_moment

    icon, colour = _BATCH_LOOK.get(batch.state, ("·", brand.PALETTE["muted"]))
    state = i18n.tr(language, console_stats.STATE_LABELS.get(batch.state, batch.state))
    row = Text(no_wrap=True, overflow="ellipsis")
    row.append(f"{icon} ", style=colour)
    row.append(f"{batch.ticket:<6} ", style=f"bold {brand.PALETTE['foreground']}")
    row.append(f"{state:<{STATE_WIDTH}} ", style=colour)
    row.append(
        f"{short_moment(batch.created_at) or '—':<11}  ", style=brand.PALETTE["muted"]
    )
    row.append(f"{short_batch(batch.batch_id)}", style=brand.PALETTE["muted"])
    progress = progress_line(batch)
    if progress:
        row.append(
            f"  {i18n.tr_text(language, progress)}", style=brand.PALETTE["foreground"]
        )
    return row


def _highlighted_batch(screen: ConsoleShell) -> str:
    """The batch highlighted in the history of `screen`; empty without one."""
    history = (
        screen.query_one("#batch-history", ListView)
        if screen.query("#batch-history")
        else None
    )
    item = history.highlighted_child if history is not None else None
    return item.name if item is not None and item.name else ""


class OrchestrationScreen(ConsoleShell):
    """Экран раздела Orchestration на общей оболочке консоли (#1388): в шапке кнопки «Команды»,
    «Восстановление», «Контейнерный маршрут» и «Ход работы»; под ней показатели, компактная
    строка состояния (lock ledger и статистика конвейера), история всех batch из `batch list` по
    строке на batch с полосой прогресса по ролям и фильтром по состоянию (Enter на batch открывает
    «Ход работы» этого batch, `t` — его хронологию) и аналитика. Команды координатора живут на
    своём экране `OrchestrationCommandsScreen`."""

    SECTION = "Orchestration"
    CRUMBS = "Главная › Оркестрация"
    AUTO_FOCUS = "#batch-history"
    NARROW_FOOTER_KEYS = ("escape", "enter", "c", "w")
    BINDINGS = [
        Binding("c", "open_commands", "Команды"),
        Binding("b", "open_board_action", "Доска задач"),
        Binding("p", "open_publish_action", "Публикация"),
        Binding("w", "open_workers_action", "Ход работы"),
        Binding("l", "open_logs_action", "Логи"),
        Binding("t", "open_batch_timeline", "Хронология"),
        Binding("r", "refresh", "Обновить"),
    ]

    CSS = SHELL_CSS + brand.shell_css("""
    OrchestrationScreen #orchestration-page { height: 1fr; padding: 0 2; }
    OrchestrationScreen #orchestration-header { height: auto; overflow-x: auto; }
    OrchestrationScreen #orchestration-title { width: 1fr; height: 1; text-style: bold; padding-right: 2; }
    OrchestrationScreen #orchestration-subtitle { width: 1fr; height: auto; margin-bottom: 1; color: $text-muted; }
    OrchestrationScreen.-wide #orchestration-subtitle, OrchestrationScreen.-spacious #orchestration-subtitle { margin-bottom: 0; }
    OrchestrationScreen.-narrow #orchestration-header { margin-bottom: 1; }
    OrchestrationScreen #orchestration-header Button { margin-left: 2; color: $primary; text-style: underline; }
    OrchestrationScreen #orchestration-header Button:hover, OrchestrationScreen #orchestration-header Button:focus { text-style: bold underline; }
    OrchestrationScreen .overview { height: auto; margin: 0; padding: 0; border: none; }
    OrchestrationScreen #pipeline-state-card { height: auto; margin: 0 0 1 0; padding: 0 1; }
    OrchestrationScreen #ledger-lock, OrchestrationScreen #pipeline-stats { height: auto; }
    OrchestrationScreen #pipeline-analytics-card, OrchestrationScreen #pipeline-analytics TabPane { height: auto; }
    OrchestrationScreen #pipeline-analytics { height: auto; }
    OrchestrationScreen #pipeline-analytics-card, OrchestrationScreen #pipeline-kpi-card { margin: 0 0 1 0; }
    OrchestrationScreen.-wide #pipeline-analytics-card, OrchestrationScreen.-spacious #pipeline-analytics-card, OrchestrationScreen.-wide #pipeline-kpi-card, OrchestrationScreen.-spacious #pipeline-kpi-card, OrchestrationScreen.-wide #pipeline-state-card, OrchestrationScreen.-spacious #pipeline-state-card { margin: 0 0 1 0; }
    OrchestrationScreen #pipeline-history { height: 18; margin: 0 0 1 0; }
    OrchestrationScreen.-wide #pipeline-history, OrchestrationScreen.-spacious #pipeline-history { margin: 0; }
    OrchestrationScreen #state-filter-card { width: 30; height: 100%; }
    OrchestrationScreen #batch-history-card { width: 1fr; height: 100%; }
    OrchestrationScreen #state-filter, OrchestrationScreen #batch-history { height: 1fr; border: none; padding: 0; }
    OrchestrationScreen #state-filter > ListItem, OrchestrationScreen #batch-history > ListItem { height: 1; padding: 0 1; }
    OrchestrationScreen #state-filter > ListItem.-zero { color: $text-muted; }
    OrchestrationScreen.-narrow #orchestration-subtitle { display: none; }
    OrchestrationScreen.-narrow #orchestration-title { width: 1fr; }
    OrchestrationScreen.-narrow #pipeline-history { layout: vertical; height: 26; }
    OrchestrationScreen.-narrow #state-filter-card { width: 100%; height: 8; }
    """)

    def __init__(
        self,
        repo: Path,
        *,
        client: ScreenClient,
        command_runner: CommandRunner = capturing_runner,
        catalog: Sequence[CoordinatorCommand] = COORDINATOR_COMMANDS,
        lock_refresh_seconds: float = 1.0,
    ) -> None:
        """Инициализирует экран раздела Orchestration.

        Состояние lock ledger перечитывается каждые ``lock_refresh_seconds``: время удержания и
        остаток до снятия по таймауту идут на живом экране без перезапуска. ``command_runner`` и
        ``catalog`` получает экран «Команды»."""
        super().__init__()
        self.repo = repo
        self._command_runner = command_runner
        self._catalog = catalog
        self._client = client
        # The snapshot is read over the network by the worker `on_mount` starts, never here on
        # the UI thread; until it arrives the overview says it is loading.
        found = OrchestrationView(
            console_reports.LedgerView(unavailable=LOADING), None, LOADING
        )
        self._view = found.ledger
        self._history = found.history
        self._kpi = found.kpi
        self._analytics = found.analytics
        self._first_lock = found
        self._lock: tuple[str, str] | None = None
        self._lock_refresh_seconds = lock_refresh_seconds
        self._selected_state = console_stats.ALL_STATES
        self._unsubscribe_events: Callable[[], None] | None = None

    @property
    def _language(self) -> str:
        return str(getattr(self.app, "language", "ru"))

    def compose_strip(self) -> ComposeResult:
        # The repository as Board and Publish show it: cut from the left, the project kept.
        yield ElidedPath(str(self.repo))

    def _sessions_label(self) -> str:
        active = sum(1 for stage in self._view.stages if not stage.finished)
        return f"{i18n.tr(self._language, 'Ход работы')} · {active}"

    def compose_content(self) -> ComposeResult:
        with VerticalScroll(id="orchestration-page"):
            # The title row holds the links; the subtitle is the line under it, as on every
            # other screen, so a narrow window never cuts it mid-sentence.
            with Horizontal(id="orchestration-header"):
                yield Static("Оркестрация", id="orchestration-title")
                yield Button("Команды", id="open-commands", compact=True)
                yield Button("Восстановление", id="open-recovery", compact=True)
                yield Button("Контейнерный маршрут", id="container-route", compact=True)
                yield Button(self._sessions_label(), id="worker-sessions", compact=True)
                yield Button("Логи", id="open-logs", compact=True)
            yield Static(
                "Конвейер batch, рабочие сессии и команды координатора.",
                id="orchestration-subtitle",
            )
            yield OrchestrationOverview(self._overview_parts)

    def sync_language(self) -> None:
        super().sync_language()
        self._paint_state()

    def _overview_parts(self) -> ComposeResult:
        """What the operator works with: the KPI, one compact card of the lock and the pipeline
        statistics, the batch history (the states with their counts on the left, every batch of
        `batch list` in the chosen state, one line each, on the right) and the analytics. Without a
        file-ledger view the state card gives its reason in place of the statistics; the history
        comes from `batch list` and stays."""
        if not self._view.unavailable:
            with SectionCard(title="Показатели", id="pipeline-kpi-card"):
                yield KpiGrid(
                    console_stats.kpi_tiles(self._kpi, self._language),
                    id="pipeline-kpi",
                )
        # The lock and the statistics are a frameless strip: the facts, not another card (#1388).
        with Vertical(id="pipeline-state-card"):
            yield Static("", id="ledger-lock", classes="no-i18n")
            yield Static("", id="pipeline-stats", classes="no-i18n")
        with Horizontal(id="pipeline-history"):
            with SectionCard(title="Состояния", id="state-filter-card"):
                # A state no batch is in stays choosable but muted, so the full ones stand out.
                counts = self._history.state_counts()
                yield ListView(
                    *(
                        ListItem(
                            Static(label, markup=False),
                            name=key,
                            classes=""
                            if key == console_stats.ALL_STATES or counts.get(key)
                            else "-zero",
                        )
                        for key, label in history_filter_items(self._history)
                    ),
                    id="state-filter",
                )
            with SectionCard(title="История конвейера", id="batch-history-card"):
                yield ListView(id="batch-history")
        if self._view.unavailable:
            return
        with SectionCard(title="Аналитика", id="pipeline-analytics-card"):
            with TabbedContent(id="pipeline-analytics"):
                for section, title in _ANALYTICS_TABS:
                    with TabPane(
                        i18n.tr(self._language, title), id=f"analytics-{section}"
                    ):
                        yield Static(
                            _analytics_table(
                                console_stats.analytics_rows(
                                    section, self._analytics, self._language
                                )
                            ),
                            classes="analytics-table no-i18n",
                        )

    def _paint_state(self) -> None:
        """The lock and statistics lines of the state card in the current language."""
        if not self.query("#pipeline-stats"):
            return
        language = self._language
        if self._lock is None and self._first_lock.lock_error != LOADING:
            self._lock = ledger_lock.current_lock_view(
                self.repo, lambda repo: first_lock(self._first_lock), language
            )
        # While the ledger loads, the statistics line already says so: the lock line stays hidden
        # instead of a second «Загрузка…».
        lock_line = self.query_one("#ledger-lock", Static)
        lock_line.display = self._lock is not None
        if self._lock is not None:
            lock_line.update(lock_panel(*self._lock))
        self.query_one("#pipeline-stats", Static).update(
            stats_line(self._view, language)
        )

    def on_mount(self) -> None:
        self._start_reload(preserve_selection=False)
        self.set_interval(self._lock_refresh_seconds, self._refresh_lock)
        subscribe = getattr(self._client, "subscribe_orchestration", None)
        if callable(subscribe):
            self._unsubscribe_events = subscribe(self._on_orchestration_events)
        self.call_after_refresh(self._paint_state)

    def on_unmount(self) -> None:
        stop = self._unsubscribe_events
        self._unsubscribe_events = None
        if stop is not None:
            stop()

    def _on_orchestration_events(self, events: list[dict[str, object]]) -> None:
        if events:
            call_from_worker(
                self, lambda: self._start_reload(preserve_selection=True)
            )

    def action_refresh(self) -> None:
        self._start_reload(preserve_selection=True)

    def _start_reload(self, *, preserve_selection: bool) -> None:
        def load() -> None:
            found = read_orchestration(self._client)
            call_from_worker(
                self,
                lambda: self._loaded(found, preserve_selection=preserve_selection),
            )

        self.run_worker(load, thread=True, exclusive=True, group="orchestration-load")

    async def _loaded(
        self, found: OrchestrationView, *, preserve_selection: bool = False
    ) -> None:
        highlighted = _highlighted_batch(self) if preserve_selection else ""
        selected_state = (
            self._selected_state if preserve_selection else console_stats.ALL_STATES
        )
        self._view, self._first_lock, self._kpi = found.ledger, found, found.kpi
        self._analytics, self._history = found.analytics, found.history
        self._lock = None
        for overview in self.query(OrchestrationOverview):
            await overview.recompose()
        self._paint_state()
        self.query_one("#worker-sessions", Button).label = self._sessions_label()
        self._show_batches(selected_state, highlighted=highlighted)
        if not preserve_selection:
            self.call_after_refresh(self.query_one("#batch-history", ListView).focus)

    def _refresh_lock(self) -> None:
        """Перечитать состояние lock ledger без его захвата и обновить панель.

        Чтение идёт в фоновом потоке, чтобы медленная файловая система не задерживала экран; текст
        строится на текущем языке консоли."""
        language = self._language

        def work() -> None:
            found = ledger_lock.current_lock_view(
                self.repo, lambda repo: self._client.ledger_lock(), language
            )
            call_from_worker(self, lambda: self._show_lock(found))

        self.run_worker(work, thread=True, exclusive=True, group="ledger-lock")

    def _show_lock(self, found: tuple[str, str]) -> None:
        self._lock = found
        if self.query("#ledger-lock"):
            lock_line = self.query_one("#ledger-lock", Static)
            lock_line.update(lock_panel(*found))
            lock_line.display = True

    def _show_batches(self, state: str, *, highlighted: str = "") -> None:
        self._selected_state = state
        history = self.query_one("#batch-history", ListView)
        history.clear()
        batches = history_rows(self._history, state)
        if not batches:
            empty = self._history.unavailable or "batch в этом состоянии нет"
            history.append(ListItem(Static(empty, markup=False)))
            return
        selected_index = 0
        for index, batch in enumerate(batches):
            if highlighted and batch.batch_id == highlighted:
                selected_index = index
            history.append(
                ListItem(
                    Static(history_batch_row(batch, self._language), classes="no-i18n"),
                    name=batch.batch_id,
                )
            )
        # Highlight the preserved or newest batch once the refreshed items are mounted.
        self.call_after_refresh(setattr, history, "index", selected_index)

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if (
            event.list_view.id == "state-filter"
            and event.item is not None
            and event.item.name
        ):
            self._show_batches(event.item.name)

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Выбор состояния показывает его batch, выбор batch открывает «Ход работы» этого batch."""
        if event.item.name is None:
            return
        if event.list_view.id == "state-filter":
            self._show_batches(event.item.name)
            self.query_one("#batch-history", ListView).focus()
        elif event.list_view.id == "batch-history":
            self.app.push_screen(batch_activity(self.repo, event.item.name))

    def action_open_commands(self) -> None:
        """`c` and the «Команды» button: the coordinator commands on their own screen."""
        self.app.push_screen(
            OrchestrationCommandsScreen(
                self.repo, command_runner=self._command_runner, catalog=self._catalog
            )
        )

    @on(Button.Pressed, "#open-commands")
    def open_commands(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_open_commands()

    def action_open_batch_timeline(self) -> None:
        """`t`: the chronology of the batch highlighted in the history."""
        batch = _highlighted_batch(self)
        if batch:
            self._open_timeline(batch)

    def _open_timeline(self, batch_id: str) -> None:
        from .reports import open_timeline

        open_timeline(self, self._client, self.repo, batch_id)

    def action_open_board_action(self) -> None:
        from .board import BoardScreen

        self.app.push_screen(BoardScreen(self.repo, self._client))

    def action_open_publish_action(self) -> None:
        from .publish import PublishScreen

        self.app.push_screen(PublishScreen(self.repo, self._client))

    def action_open_workers_action(self) -> None:
        from .worker_observation import WorkerObservationScreen

        self.app.push_screen(WorkerObservationScreen(self.repo))

    def action_open_logs_action(self) -> None:
        from .telemetry import TelemetryScreen

        self.app.push_screen(
            TelemetryScreen(self.repo, self._client, batch=_highlighted_batch(self))
        )

    @on(Button.Pressed, "#open-recovery")
    def open_recovery(self, event: Button.Pressed) -> None:
        """Opens the recovery screen in the same shell; the highlighted batch is preselected. The
        screen lists the runtime store's batches and asks the core before offering recovery."""
        from .recovery import RecoveryScreen

        event.stop()
        self.app.push_screen(
            RecoveryScreen(self.repo, self._client, batch=_highlighted_batch(self))
        )

    @on(Button.Pressed, "#container-route")
    def open_container_route(self, event: Button.Pressed) -> None:
        """Opens the container route on the shared shell; the highlighted batch is preselected,
        and nothing runs until an explicit action there."""
        from .container_route import ContainerRouteScreen

        event.stop()
        self.app.push_screen(
            ContainerRouteScreen(
                self.repo,
                self._client,
                batch=_highlighted_batch(self),
                command_runner=self._command_runner,
            )
        )

    @on(Button.Pressed, "#worker-sessions")
    def open_worker_sessions(self, event: Button.Pressed) -> None:
        from .worker_observation import WorkerObservationScreen

        event.stop()
        self.app.push_screen(WorkerObservationScreen(self.repo))

    @on(Button.Pressed, "#open-logs")
    def open_logs(self, event: Button.Pressed) -> None:
        from .telemetry import TelemetryScreen

        event.stop()
        self.app.push_screen(
            TelemetryScreen(self.repo, self._client, batch=_highlighted_batch(self))
        )


class OrchestrationCommandsScreen(ConsoleShell, CommandMenuScreen):
    """Команды координатора по группам на своём экране (#1388): его открывает кнопка «Команды»
    в шапке Оркестрации, как «Восстановление» и «Контейнерный маршрут». Каждая команда открывает
    форму параметров; необратимые отмечены ▲, вывод последней команды закреплён внизу."""

    SECTION = "Orchestration"
    IS_SECTION_ROOT = False
    CRUMB = "Команды"
    CRUMBS = "Главная › Оркестрация › Команды"
    NARROW_FOOTER_KEYS = ("escape", "enter", "y")

    # The shell's rules plus this screen's own. Textual matches a type selector along the first base
    # class only, so `CommandMenuScreen` rules never reach this screen: everything it needs is here.
    CSS = SHELL_CSS + brand.shell_css("""
    OrchestrationCommandsScreen #orchestration-commands-page { height: 1fr; padding: 0 2; }
    OrchestrationCommandsScreen #command-body { height: 1fr; margin: 0 0 1 0; }
    OrchestrationCommandsScreen #command-menu-card { height: 100%; }
    OrchestrationCommandsScreen.-wide #command-menu-card, OrchestrationCommandsScreen.-spacious #command-menu-card { width: 48; }
    OrchestrationCommandsScreen #command-detail-card { width: 1fr; height: 100%; }
    OrchestrationCommandsScreen #command-menu, OrchestrationCommandsScreen #command-detail-scroll, OrchestrationCommandsScreen #command-output-scroll { height: 1fr; margin: 0; padding: 0; border: none; }
    OrchestrationCommandsScreen #command-output-card { height: 10; margin: 0; }
    OrchestrationCommandsScreen #command-menu > ListItem { height: 1; padding: 0 1; }
    OrchestrationCommandsScreen #command-menu Static { height: 1; text-wrap: nowrap; text-overflow: ellipsis; }
    OrchestrationCommandsScreen .group-title { color: $text-muted; text-style: bold; }
    OrchestrationCommandsScreen.-narrow #command-body { layout: vertical; }
    OrchestrationCommandsScreen.-narrow #command-menu-card { width: 100%; height: 1fr; }
    OrchestrationCommandsScreen.-narrow #command-detail-card { width: 100%; height: 9; }
    """)

    def __init__(
        self,
        repo: Path,
        *,
        command_runner: CommandRunner = capturing_runner,
        catalog: Sequence[CoordinatorCommand] = COORDINATOR_COMMANDS,
    ) -> None:
        super().__init__(repo, command_runner=command_runner)
        # Recovery commands run only as confirmed server jobs from the Recovery screen; this
        # menu runs its entries through the local runner, so it never offers them.
        self._entries = {
            entry.key: entry for entry in catalog if entry.path[0] != "recovery"
        }

    def compose_strip(self) -> ComposeResult:
        yield ElidedPath(str(self.repo))

    def compose_content(self) -> ComposeResult:
        with Vertical(id="orchestration-commands-page"):
            yield from self.compose_commands()

    def sync_language(self) -> None:
        ConsoleShell.sync_language(self)
        CommandMenuScreen.sync_language(self)

    def menu_items(self) -> Sequence[tuple[str, str]]:
        """Команды координатора по группам; необратимые отмечены ▲."""
        ordered = sorted(
            self._entries.values(),
            key=lambda entry: _GROUP_ORDER.index(_group_title(entry.group)),
        )
        return [
            (
                entry.key,
                (
                    f"{icons.STATUS_ICONS['warn']} "
                    if entry.needs_confirmation
                    else "   "
                )
                + i18n.tr(self._language, entry.title),
            )
            for entry in ordered
        ]

    def menu_group(self, key: str) -> str:
        return _group_title(self._entries[key].group)

    def menu_detail(self, key: str) -> Text:
        entry = self._entries[key]
        return describe_command(
            i18n.tr(self._language, entry.title),
            entry.reversibility,
            self.display_cli(entry.cli_line(self.repo)),
            [field.dest for field in entry.fields],
            language=self._language,
        )

    def menu_cli_line(self, key: str) -> str:
        return self._entries[key].cli_line(self.repo)

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        """Выбор команды открывает форму её параметров."""
        if event.item.name is None or event.list_view.id != "command-menu":
            return
        entry = self._entries[event.item.name]

        def on_form_closed(values: "dict[str, str] | None") -> None:
            """Коллбэк закрытия модальной формы параметров с запуском команды при подтверждении."""
            if values is not None:
                self._run(entry, values)

        self.app.push_screen(
            CoordinatorCommandFormScreen(entry, self.repo), on_form_closed
        )

    def _run(self, entry: CoordinatorCommand, values: Mapping[str, str]) -> None:
        """Формирует аргументы и запускает команду координатора через runner."""
        if entry.key == "dispatch-send" and "--visibility=background" not in values.get(
            "adapter_arg", ""
        ):
            from .worker_observation import WorkerObservationScreen

            screen = WorkerObservationScreen(self.repo, values.get("dispatch"))
            self.app.push_screen(screen)
            self.app.call_after_refresh(
                screen.launch,
                process_argv(entry.cli_argv(self.repo, values)),
                self._command_runner,
            )
            return
        self.run_process(
            entry.cli_line(self.repo, values),
            process_argv(entry.cli_argv(self.repo, values)),
        )
