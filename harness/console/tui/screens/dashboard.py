"""The console's home screen: what needs attention first, short cards, the full report on demand
and a numbered section menu - Diagnostics, Harness, Orchestration, Reports, Repo Map, Help."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Callable, cast

from rich.cells import cell_len
from rich.markup import escape
from rich.table import Table
from rich.text import Text
from textual.app import ComposeResult
from textual import events
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Button, ListItem, ListView, Static

from ...kernel import brand, i18n
from .. import task_titles
from ..chrome import TopBar
from ..session_card import elapsed_text, session_row
from ..shell import (
    CONFIGURATION_SECTION,
    HOME_SECTION,
    SECTIONS,
    SHELL_CSS,
    ConsoleShell,
    ShellIds,
    ElidedPath,
    Fold,
    JumpLink,
    SectionCard,
    SeparatorWrap,
    check_route,
    section_badges,
)
from ...kernel import reports
from ...kernel import data as console_data
from ..client import ScreenClient
from ...kernel.data import DashboardData
from ...kernel.runner import CommandRunner, capturing_runner
from ...kernel.home_snapshot import HomeContext as HomeContext, HomeSnapshot
from ....health.model import CheckResult, Status
from .. import icons
from .commands import call_from_worker

DRIFT_LABELS = {"clean": "нет", "drift": "есть", "missing": "не установлен"}
DRIFT_LABELS_EN = {"clean": "none", "drift": "yes", "missing": "not installed"}


def _status_label(status: str) -> str:
    """A status as its symbol plus its word, so it never rests on colour alone: `■ fail`."""
    return f"{icons.STATUS_ICONS.get(status, '·')} {status}"


def _counter(name: str, value: int, color: str) -> str:
    """A health counter with its status symbol, coloured only when it is non-zero so a clean
    report stays calm."""
    text = f"{icons.STATUS_ICONS.get(name, '·')} {name}={value}"
    return f"[{color}]{text}[/]" if value else f"[{brand.PALETTE['muted']}]{text}[/]"


def _summary_label(label: str) -> str:
    return f"[bold {brand.PALETTE['primary']}]{escape(label)}:[/]"


_DIGEST = re.compile(r"\b([0-9a-f]{12})[0-9a-f]{20,}\b")


def _render_summary(
    data: DashboardData, *, online: bool = False, language: str = "ru"
) -> str:
    return _DIGEST.sub(
        r"\1…", _render_summary_full(data, online=online, language=language)
    )


def _render_summary_full(
    data: DashboardData, *, online: bool = False, language: str = "ru"
) -> str:
    def t(text: str) -> str:
        return i18n.tr_text(language, text)

    active_batches = (
        str(data.active_batches)
        if data.active_batches is not None
        else t("не подключено")
    )
    mode = "online" if online else "offline"
    # The Repo Map message joins its facts with "; ": one fact per line keeps it readable.
    first, *rest = data.repo_map_tier.split("; ")
    first = first.removeprefix("Repo Map").lstrip(": ")
    repo_map_lines = [f"{_summary_label('repo map')} {escape(first)}"]
    for part in rest:
        part = part.removeprefix("Repo Map ")
        label, separator, value = part.partition(": ")
        repo_map_lines.append(
            f"  {_summary_label(label)} {escape(value)}"
            if separator
            else f"  {escape(part)}"
        )
    memory = t("не определено")
    if data.memory_index is not None:
        check = data.memory_index
        color = brand.PALETTE[
            {"ok": "success", "warn": "warning", "fail": "error", "skipped": "muted"}[
                check.status
            ]
        ]
        memory = f"[{color}]{_status_label(check.status)}[/] — {escape(check.message)}"
    lines = [
        f"{_summary_label(f'health ({mode})')} "
        f"{_counter('ok', data.ok, brand.PALETTE['success'])} "
        f"{_counter('warn', data.warn, brand.PALETTE['warning'])} "
        f"{_counter('fail', data.fail, brand.PALETTE['error'])} "
        f"{_counter('skipped', data.skipped, brand.PALETTE['muted'])}",
        f"{_summary_label('active batches')} {active_batches}",
        "\n".join(repo_map_lines),
        f"{_summary_label('memory')} {memory}",
        f"{_summary_label('harness')} {escape(data.harness_version)} (drift: {escape(data.drift_state)})",
    ]
    if data.problems:
        lines.append("")
        lines.append(_summary_label(t("ошибки и предупреждения")))
        colors = {"fail": brand.PALETTE["error"], "warn": brand.PALETTE["warning"]}
        lines.extend(
            f"  [{colors.get(status, brand.PALETTE['muted'])}]"
            f"{label}{' ' * max(0, 6 - cell_len(label))}[/] "
            f"{escape(check_id)} — {escape(message)}"
            for status, check_id, message in data.problems
            for label in (_status_label(status),)
        )
    return "\n".join(lines)


def _color(status: str) -> str:
    return brand.STATUS_COLORS[status]


def _tokens(language: str, count: int) -> str:
    """`38 400 токенов` / `38,400 tokens`: thousands grouped as each language writes them."""
    _count, noun = i18n.count_noun(
        language, count, ("токен", "токена", "токенов"), ("token", "tokens")
    ).split(" ", 1)
    grouped = f"{count:,}"
    return f"{grouped.replace(',', ' ') if language == 'ru' else grouped} {noun}"


def _value(text: str, status: str | None = None, language: str = "ru") -> Text:
    """A fact's value in `language`; a status value carries its symbol and colour."""
    text = i18n.tr_text(language, text)
    if status is None:
        return Text(text)
    return Text(f"{icons.STATUS_ICONS[status]} {text}", style=_color(status))


def _dashboard_data(snapshot: HomeSnapshot) -> DashboardData:
    """The dashboard data a Home snapshot carries, for the renderers that read `DashboardData`."""
    health, state = snapshot.health, snapshot.memory.state
    return DashboardData(
        ok=health.ok,
        warn=health.warn,
        fail=health.fail,
        skipped=health.skipped,
        repo_map_tier=snapshot.repo_map.message,
        harness_version=snapshot.harness_version,
        drift_state=snapshot.drift,
        active_batches=snapshot.active_batches,
        problems=tuple(
            (problem.status, problem.id, problem.message)
            for problem in snapshot.problems
        ),
        memory_index=CheckResult(
            id="memory.index",
            group="memory",
            status=cast(Status, state.status),
            message=state.message,
        )
        if state is not None
        else None,
    )


def _snapshot_facts(
    data: DashboardData,
    snapshot: HomeSnapshot,
    banner: brand.BannerInfo,
    project: str,
    language: str = "ru",
) -> list[tuple[str, str, list[tuple[str, Text]]]]:
    """The context cards of the home screen, `(id, title, [(label, value)])`, filled only from facts
    the console reads: health checks, the ledger, the cached Repo Map and the memory policy. A fact
    the console does not have is `—`, never an example."""

    def plain(text: str) -> Text:
        return _value(text, language=language)

    def tinted(text: str, colour: str, bold: bool = False) -> Text:
        value = _value(text, language=language)
        value.stylize(f"{'bold ' if bold else ''}{brand.PALETTE[colour]}")
        return value

    missing = Text("—", style=brand.PALETTE["muted"])
    if banner.installed_version or banner.installed_commit:
        installed = Text(
            banner.installed_version or "", style=f"bold {brand.PALETTE['foreground']}"
        )
        if banner.installed_version and banner.installed_commit:
            installed.append(" · ", style=brand.PALETTE["muted"])
        installed.append(banner.installed_commit or "", style=brand.PALETTE["muted"])
    elif data.drift_state == "missing":
        installed = plain("не установлен")
    else:
        installed = missing
    drift_status = {"clean": "ok", "drift": "warn"}.get(data.drift_state, "skipped")
    drift_labels = DRIFT_LABELS if language == "ru" else DRIFT_LABELS_EN
    drift = Text(
        f"{icons.STATUS_ICONS[drift_status]} "
        f"{drift_labels.get(data.drift_state, i18n.tr_text(language, data.drift_state))}",
        style=_color(drift_status),
    )
    batches = (
        tinted(str(data.active_batches), "success", bold=True)
        if data.active_batches
        else tinted(str(data.active_batches), "muted")
        if data.active_batches is not None
        else tinted("не подключено", "muted")
    )
    tier = snapshot.repo_map.tier
    head_map = snapshot.repo_map.head_map
    if head_map is None:
        repo_map = [
            (
                "Уровень",
                tinted(tier, "primary") if tier else tinted("не установлен", "muted"),
            ),
            ("Актуальность", _value("нет карты для HEAD", "skipped", language)),
        ]
    else:
        repo_map = [
            ("Уровень", tinted(tier or "", "primary")),
            ("Актуальность", _value("карта для HEAD", "ok", language)),
            ("Файлов", tinted(str(head_map.files), "foreground", bold=True)),
            ("Связей", tinted(str(head_map.edges), "foreground", bold=True)),
            ("Источник", tinted(head_map.origin, "muted")),
            (
                "Объём",
                tinted(f"≈{_tokens(language, head_map.estimated_tokens)}", "muted"),
            ),
        ]
    memory = snapshot.memory.policy
    check = data.memory_index
    state = (
        _value(check.message, check.status, language) if check is not None else missing
    )
    if memory is None:
        memory_rows = [("Состояние", state)]
    else:
        indexed = (
            plain(
                i18n.count_noun(
                    language,
                    memory.indexed,
                    ("документ", "документа", "документов"),
                    ("document", "documents"),
                )
            )
            if memory.indexed is not None
            else missing
        )
        limit = (
            plain(f"{memory.top_k} · {_tokens(language, memory.max_tokens)}")
            if memory.top_k is not None and memory.max_tokens is not None
            else missing
        )
        memory_rows = [
            ("Состояние", state),
            ("Индекс", indexed),
            (
                "Источники",
                tinted(" · ".join(memory.source_types), "primary")
                if memory.source_types
                else missing,
            ),
            ("Лимит поиска", limit),
        ]
    return [
        (
            "card-project",
            "Контекст проекта",
            [
                ("Проект", tinted(project, "foreground", bold=True)),
                (
                    "Ветка",
                    Text(banner.branch, style=brand.PALETTE["primary"])
                    if banner.branch
                    else missing,
                ),
            ],
        ),
        (
            "card-harness",
            "Harness",
            [
                ("Установлен", installed),
                (
                    "Модули",
                    tinted(" · ".join(banner.capabilities), "primary")
                    if banner.capabilities
                    else missing,
                ),
                ("Дрейф", drift),
            ],
        ),
        ("card-orchestration", "Оркестрация", [("Активных batch", batches)]),
        ("card-repo-map", "Repo Map", repo_map),
        ("card-memory", "Память проекта", memory_rows),
    ]


# The glyph in front of each context group's title on the home screen.
CONTEXT_ICONS = icons.CONTEXT_ICONS


def context_title(card_id: str, title: str, language: str) -> Text:
    """A context group's title: its glyph in the accent colour, then the title in bold."""
    head = Text(
        f"{CONTEXT_ICONS.get(card_id, icons.CONTEXT_FALLBACK)} ",
        style=f"bold {brand.PALETTE['primary']}",
    )
    head.append(i18n.tr(language, title), style=f"bold {brand.PALETTE['foreground']}")
    return head


def context_facts(rows: list[tuple[str, Text]], language: str) -> Table:
    """A context group's facts: muted labels as wide as the group's longest one, coloured values
    that wrap at their separators (`-`, `/`, `.`), never inside a word."""
    labels = [i18n.fact_label(language, label) for label, _ in rows]
    label_width = max((cell_len(label) for label in labels), default=0)
    table = Table.grid(padding=(0, 1), expand=True)
    table.add_column(width=label_width, no_wrap=True, style=brand.PALETTE["muted"])
    table.add_column(ratio=1, overflow="fold")
    for label, (_, value) in zip(labels, rows):
        table.add_row(label, SeparatorWrap(value))
    return table


def _render_mark() -> Text:
    return Text("\n".join(brand.LOGO), style=f"bold {brand.PALETTE['primary']}")


def _render_banner(info: brand.BannerInfo, language: str = "ru") -> Text:
    """Console version and project context beside the mark; the installed Harness is on its card."""
    blank, title, _installation, repo, branch = brand.banner_lines(info)
    banner = Text(blank + "\n")
    banner.append(title + "\n", style=f"bold {brand.PALETTE['primary']}")
    banner.append(repo + "\n", style=brand.PALETTE["foreground"])
    banner.append(i18n.tr_text(language, branch), style=brand.PALETTE["muted"])
    return banner


def _default_banner(repo: Path) -> brand.BannerInfo:
    return brand.collect_banner(repo, console_data.harness_version())


class DashboardScreen(ConsoleShell):
    """Home screen: attention list and cards, the full report on demand, a numbered section menu."""

    # The section menu owns the keyboard on arrival.
    AUTO_FOCUS = "#section-menu"
    SECTION = HOME_SECTION
    CRUMBS = "Главная"
    HAS_CONTEXT = True
    # Home is the bottom of the screen stack: Esc has nowhere to go.
    CAN_GO_BACK = False
    NARROW_FOOTER_KEYS = ("f1", "f2")
    # Beside the content from 140 columns; narrower, one folded card under it.
    CONTEXT_SIDE_MIN = 140
    CONTEXT_TITLE = "Контекст проекта"
    CONTEXT_SUMMARY = "ветка, Harness, Repo Map, память"
    IDS = ShellIds(
        navigation="dashboard-sections",
        menu="section-menu",
        content="dashboard-main",
        breadcrumbs="dashboard-breadcrumbs",
        toggle="dashboard-menu",
        body="dashboard-body",
        context="dashboard-context",
    )
    BINDINGS = [
        Binding("r", "checks_offline", "Офлайн"),
        Binding("o", "checks_online", "Онлайн"),
    ]
    DEFAULT_CSS = brand.shell_css("""
    DashboardScreen { overflow: hidden hidden; }
    DashboardScreen #dashboard-overview { width: 1fr; height: 1fr; padding: 0 2; overflow-y: auto; }
    DashboardScreen #dashboard-title { height: 1; text-style: bold; }
    DashboardScreen #dashboard-subtitle { height: 1; color: $text-muted; margin-bottom: 1; }
    DashboardScreen.-wide #dashboard-subtitle, DashboardScreen.-spacious #dashboard-subtitle { margin-bottom: 0; }
    DashboardScreen #dashboard-attention-card { margin-bottom: 1; }
    DashboardScreen.-wide #dashboard-attention-card, DashboardScreen.-spacious #dashboard-attention-card { margin-bottom: 0; }
    DashboardScreen #dashboard-attention, DashboardScreen #dashboard-problems { height: auto; }
    DashboardScreen .problem-row { height: auto; border-bottom: solid $border-subtle; }
    DashboardScreen .problem-row:last-of-type { border-bottom: none; }
    DashboardScreen .problem-symbol { width: 2; height: 1; margin-right: 1; }
    DashboardScreen .problem-text { width: 1fr; height: auto; }
    DashboardScreen .problem-title { height: 1; color: $foreground; text-wrap: nowrap; text-overflow: ellipsis; }
    DashboardScreen .problem-caption { height: 1; color: $text-muted; text-wrap: nowrap; text-overflow: ellipsis; }
    DashboardScreen .problem-row JumpLink { margin-left: 2; }
    DashboardScreen #dashboard-check { height: 1; margin-bottom: 1; }
    DashboardScreen.-wide #dashboard-check, DashboardScreen.-spacious #dashboard-check { margin-bottom: 0; }
    DashboardScreen #dashboard-check-label { width: auto; padding-right: 2; color: $text-muted; }
    DashboardScreen #dashboard-attention-mode { width: 1fr; color: $text-muted; padding-left: 2; }
    DashboardScreen #home-sessions-card { margin-bottom: 1; }
    DashboardScreen.-wide #home-sessions-card, DashboardScreen.-spacious #home-sessions-card { margin-bottom: 0; }
    DashboardScreen #home-sessions { height: auto; border: none; }
    DashboardScreen #home-sessions > ListItem { height: 1; padding: 0 1 0 0; border-left: solid transparent; }
    DashboardScreen #home-sessions > ListItem.-highlight { background: $row-highlight; text-style: none; color: $foreground; border-left: solid $selection-edge; }
    DashboardScreen #home-sessions Static { height: 1; }
    DashboardScreen #home-sessions-hint, DashboardScreen #home-empty { height: auto; color: $text-muted; }
    DashboardScreen #dashboard-details > Contents { overflow-y: auto; max-height: 12; }
    DashboardScreen #dashboard-summary, DashboardScreen #brand-info { height: auto; }
    DashboardScreen #brand { height: auto; }
    DashboardScreen #brand-mark { width: 15; }
    DashboardScreen .context-panel .section-card { margin-top: 1; }
    DashboardScreen .context-panel .context-fold { margin-top: 0; }
    DashboardScreen.-narrow #dashboard-overview { height: auto; padding: 0 2; }
    DashboardScreen.-fold-context #dashboard-overview { height: auto; }
    DashboardScreen.-narrow #dashboard-title { height: 1; }
    DashboardScreen.-narrow #dashboard-subtitle { display: none; }
    DashboardScreen.-narrow .problem-row { border-bottom: none; }
    DashboardScreen.-narrow #dashboard-check { margin-bottom: 0; }
    DashboardScreen.-narrow .problem-caption, DashboardScreen.-narrow #dashboard-check-label, DashboardScreen.-narrow #home-sessions-hint { display: none; }
    DashboardScreen.-narrow .context-fold .section-card { margin-top: 0; }
    """)
    # The shell's rules plus this screen's own, which must outrank the app's generic widget rules.
    CSS = SHELL_CSS + brand.shell_css("""
    .shell #dashboard-context { padding: 0 1; }
    .shell .context-group { height: auto; margin-bottom: 1; }
    .shell .context-group-title { height: 1; margin-bottom: 0; }
    .shell.-spacious #dashboard-context { width: 42; }
    .shell.-fold-context #dashboard-context { padding: 0 2; border-top: none; background: $background; scrollbar-gutter: auto; }
    .shell.-fold-context #dashboard-body > .shell-content { min-height: 0; height: auto; }
    .shell #home-sessions, .shell #home-sessions:focus { border: none; }
    .shell #home-sessions > ListItem.-highlight { background: $row-highlight; color: $foreground; text-style: none; border-left: solid $selection-edge; }
    """)

    def __init__(
        self,
        repo: Path,
        *,
        home_client: ScreenClient,
        collect_banner: Callable[[Path], brand.BannerInfo] = _default_banner,
        command_runner: CommandRunner = capturing_runner,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
        collect_titles: task_titles.TaskTitlesLoader | None = None,
        snapshot: HomeSnapshot | None = None,
    ) -> None:
        super().__init__()
        self.repo = repo
        self._now = now
        self._home_client = home_client
        self._collect_banner = collect_banner
        self._collect_titles = (
            collect_titles
            if collect_titles is not None
            else task_titles.load_task_titles
        )
        self._titles: dict[str, str] = {}
        self._title_generation = 0
        self._command_runner = command_runner
        # The first snapshot, when the opener already read it to handle a failed first request.
        self._snapshot: HomeSnapshot | None = snapshot
        self._language = "ru"
        self._data: DashboardData | None = None
        self._online = False
        self._banner: brand.BannerInfo | None = None
        self._stop_events: Callable[[], None] | None = None
        self._sections: dict[str, Callable[[], Screen[None]]] = {
            "Diagnostics": self._diagnostics,
            "Harness": self._harness,
            "Orchestration": self._orchestration,
            "Reports": self._reports,
            "Repo Map": self._repo_map,
            CONFIGURATION_SECTION: self._configuration,
            "Help": self._help,
            "Board": self._board,
            "Agent activity": self._activity,
            "Publish": self._publish,
        }

    def compose(self) -> ComposeResult:
        self._load()
        yield from super().compose()

    def on_mount(self) -> None:
        super().on_mount()
        self._refresh_titles()
        self._subscribe_events()

    def _subscribe_events(self) -> None:
        subscribe = getattr(self._home_client, "subscribe_orchestration", None)
        if not callable(subscribe):
            return

        def on_events(events: list[dict[str, object]]) -> None:
            if not events:
                return
            call_from_worker(self, self._refresh_live)

        self._stop_events = subscribe(on_events)

    def _refresh_live(self) -> None:
        """Silently refresh Home snapshot and active sessions after an orchestration event."""
        if not self.is_mounted:
            return
        repo, online = self.repo, self._online

        def work() -> None:
            try:
                snapshot = self._home_client.home(force=False, online=online)
                stages = self._home_sessions()
            except Exception:
                return

            async def apply() -> None:
                if not self.is_mounted or self.repo != repo:
                    return
                self._apply(snapshot, online=online)
                await self._replace_sessions(stages)

            call_from_worker(self, apply)

        self.run_worker(work, thread=True, exclusive=True, group="dashboard-live")

    async def _replace_sessions(self, stages: list[reports.StageEntry]) -> None:
        card = self.query_one("#home-sessions-card", SectionCard)
        card.set_note(str(len(stages)))
        list_view = self.query_one("#home-sessions", ListView)
        await list_view.clear()
        for stage in stages:
            await list_view.append(
                ListItem(
                    Static(self._session_row(stage), classes="no-i18n"),
                    name=stage.dispatch_id,
                )
            )

    def on_resize(self, event: events.Resize) -> None:
        super().on_resize(event)
        self._repaint_sessions()

    def _repaint_sessions(self) -> None:
        """Re-render the session rows; the ledger is read off the UI thread."""
        if not self.is_mounted:
            return
        repo = self.repo

        def work() -> None:
            stages = {stage.dispatch_id: stage for stage in self._home_sessions()}

            def apply() -> None:
                if not self.is_mounted or self.repo != repo:
                    return
                for item in self.query("#home-sessions > ListItem").results(ListItem):
                    if item.name in stages:
                        item.query_one(Static).update(
                            self._session_row(stages[item.name])
                        )

            call_from_worker(self, apply)

        self.run_worker(work, thread=True, exclusive=True, group="dashboard-sessions")

    def _refresh_titles(self) -> None:
        """Read optional tracker facts off the UI thread; only the latest pass may repaint."""
        self._title_generation += 1
        generation, repo = self._title_generation, self.repo
        self._titles = {}
        self._repaint_sessions()

        def work() -> None:
            tickets = list(
                dict.fromkeys(stage.ticket for stage in self._home_sessions())
            )
            if not tickets:
                return
            try:
                titles = self._collect_titles(repo, tickets)
            except Exception:
                # Optional tracker data must never take down the console or expose CLI errors.
                titles = {}

            def apply() -> None:
                if (
                    self.is_mounted
                    and self in self.app.screen_stack
                    and generation == self._title_generation
                    and self.repo == repo
                    and getattr(self.app, "repo", repo) == repo
                ):
                    self._titles = titles
                    self._repaint_sessions()

            call_from_worker(self, apply)

        self.run_worker(work, thread=True, exclusive=True, group="dashboard-titles")

    def _load(self) -> None:
        banner = self._collect_banner(self.repo)
        # The facts come from the console server; only the banner and the sessions are local.
        if self._snapshot is None:
            self._snapshot = self._home_client.home()
        data = _dashboard_data(self._snapshot)
        self._publish_counts(data)
        self._language = getattr(self.app, "language", "ru")
        self._data, self._online, self._banner = data, False, banner

    def menu_item_id(self, name: str) -> str | None:
        return {"Open project": "open-project", "Update Harness": "update-harness"}.get(
            name
        )

    def compose_strip(self) -> ComposeResult:
        yield ElidedPath(str(self.repo), id="dashboard-path")
        yield Button(
            "Открыть другой проект →",
            id="dashboard-open-project",
            compact=True,
            classes="wide-only",
        )
        yield Button(
            "Проект →",
            id="dashboard-open-project-short",
            compact=True,
            classes="narrow-only",
        )

    def compose_content(self) -> ComposeResult:
        data, banner = self._data, self._banner
        assert data is not None and banner is not None
        with Vertical(id="dashboard-overview"):
            yield Static("Рабочее пространство", id="dashboard-title")
            yield Static(
                "Продолжите работу в выбранной сессии или откройте другой проект.",
                id="dashboard-subtitle",
            )
            with SectionCard(
                title="Требует внимания",
                note=str(len(data.problems)),
                id="dashboard-attention-card",
                classes="-alert" if data.problems else "",
            ):
                status = Static(
                    self._attention_status(data),
                    id="dashboard-attention",
                    classes="no-i18n",
                )
                status.display = not data.problems
                yield status
                yield Vertical(*self._problem_rows(data), id="dashboard-problems")
            with Horizontal(id="dashboard-check"):
                yield Static("ПРОВЕРКА", id="dashboard-check-label")
                with Horizontal(classes="segment"):
                    yield Button(
                        i18n.ui(self._language, "offline"),
                        id="dashboard-offline",
                        compact=True,
                        classes="-on",
                    )
                    yield Static("│", classes="segment-sep no-i18n")
                    yield Button(
                        i18n.ui(self._language, "online"),
                        id="dashboard-online",
                        compact=True,
                    )
                yield Static(
                    self._attention_mode(data, language=self._language),
                    id="dashboard-attention-mode",
                    classes="no-i18n",
                )
            stages = (
                []
                if self._snapshot is not None
                and self._snapshot.store is not None
                and self._snapshot.store.reason
                else self._home_sessions(interactive=True)
            )
            with SectionCard(
                title="Рабочие сессии", note=str(len(stages)), id="home-sessions-card"
            ):
                yield ListView(
                    *(
                        ListItem(
                            Static(self._session_row(stage), classes="no-i18n"),
                            name=stage.dispatch_id,
                        )
                        for stage in stages
                    ),
                    id="home-sessions",
                )
                if stages:
                    yield Static(
                        "↑↓ выбор · Enter — открыть наблюдение. Выбор сессии не запускает новый процесс.",
                        id="home-sessions-hint",
                    )
                else:
                    yield Static(
                        "Активных сессий нет. Откройте «Оркестрация», чтобы выбрать задачу.",
                        id="home-empty",
                    )
            with Fold(
                title="Подробный технический отчёт",
                summary=self._checks_summary(data),
                collapsed=True,
                id="dashboard-details",
            ):
                with Horizontal(id="brand"):
                    yield Static(_render_mark(), id="brand-mark")
                    yield Static(
                        _render_banner(banner, self._language),
                        id="brand-info",
                        classes="no-i18n",
                    )
                yield Static(
                    _render_summary(data, language=self._language),
                    id="dashboard-summary",
                    classes="no-i18n",
                )

    def compose_context(self) -> ComposeResult:
        for card_id, title, rows in self._facts():
            with Vertical(id=card_id, classes="context-group"):
                yield Static(
                    context_title(card_id, title, self._language),
                    id=f"{card_id}-title",
                    classes="context-group-title no-i18n",
                )
                yield Static(
                    context_facts(rows, self._language),
                    id=f"{card_id}-facts",
                    classes="no-i18n",
                )

    def _paint_context(self) -> None:
        """The context groups in the current language."""
        for card_id, title, rows in self._facts():
            self.query_one(f"#{card_id}-title", Static).update(
                context_title(card_id, title, self._language)
            )
            self.query_one(f"#{card_id}-facts", Static).update(
                context_facts(rows, self._language)
            )

    def _facts(self) -> list[tuple[str, str, list[tuple[str, Text]]]]:
        data, banner, snapshot = self._data, self._banner, self._snapshot
        assert data is not None and banner is not None and snapshot is not None
        return _snapshot_facts(data, snapshot, banner, self.repo.name, self._language)

    def _session_row(self, stage: reports.StageEntry) -> Table:
        return session_row(
            ticket=stage.ticket,
            role=stage.role,
            dispatch_id=stage.dispatch_id,
            state=stage.state,
            language=self._language,
            elapsed=elapsed_text(
                reports.timestamp(stage.at), self._now(), self._language
            ),
            title=self._titles.get(stage.ticket, ""),
            narrow=self.app.size.width < brand.NARROW_WIDTH,
        )

    def _home_sessions(self, *, interactive: bool = False) -> list[reports.StageEntry]:
        """Every unfinished session, the most recently recorded first. A read on the UI thread
        (`interactive`) waits for the runtime store a shorter time than one in a worker."""
        view = reports.load_ledger_view(
            self.repo,
            read_timeout=(
                reports.INTERACTIVE_STORE_READ_TIMEOUT_SECONDS
                if interactive
                else reports.STORE_READ_TIMEOUT_SECONDS
            ),
        )
        return sorted(
            (stage for stage in view.stages if not stage.finished),
            key=lambda stage: stage.at,
            reverse=True,
        )

    def _checks_summary(self, data: DashboardData) -> str:
        total = data.ok + data.warn + data.fail + data.skipped
        return i18n.checks_count(self._language, total, data.skipped)

    def _attention_status(self, data: DashboardData) -> str:
        """The line above the problems: empty while there are problems, else that there are none."""
        if data.problems:
            return ""
        return (
            f"[{_color('ok')}]{icons.STATUS_ICONS['ok']} "
            f"{i18n.tr_text(self._language, 'Проблем не найдено')}[/]"
        )

    def _problem_rows(self, data: DashboardData) -> list[Widget]:
        """Every failed and warning check: its symbol, readable title, what and where, and a jump
        to the section that deals with it. Only the symbol carries the status colour."""
        rows: list[Widget] = []
        for status, check_id, message in data.problems:
            route = check_route(check_id, self._language)
            title = Static(route.title, classes="problem-title no-i18n", markup=False)
            title.tooltip = f"{route.title}\n{check_id} · {message}"
            # A check without a readable title is titled by its id; its caption then names only
            # what happened, not the id a second time.
            caption = Static(
                message if route.title == check_id else f"{check_id} · {message}",
                classes="problem-caption no-i18n",
                markup=False,
            )
            caption.tooltip = f"{check_id} · {message}"
            rows.append(
                Horizontal(
                    Static(
                        Text(icons.STATUS_ICONS.get(status, "·"), style=_color(status)),
                        classes="problem-symbol no-i18n",
                    ),
                    Vertical(
                        title,
                        caption,
                        classes="problem-text",
                    ),
                    JumpLink(route.section),
                    classes="problem-row",
                )
            )
        return rows

    def _render_attention(self, data: DashboardData) -> None:
        card = self.query_one("#dashboard-attention-card", SectionCard)
        card.set_class(bool(data.problems), "-alert")
        card.set_note(str(len(data.problems)))
        status = self.query_one("#dashboard-attention", Static)
        status.update(self._attention_status(data))
        status.display = not data.problems
        problems = self.query_one("#dashboard-problems", Vertical)
        problems.remove_children()
        problems.mount_all(self._problem_rows(data))

    def sync_language(self) -> None:
        """Re-label the section menu after the console language changed."""
        language = getattr(self.app, "language", "ru")
        if language == self._language:
            return
        self._language = language
        self._render_menu()
        self._repaint()
        self._repaint_sessions()

    def _repaint(self) -> None:
        """Re-render the data-driven texts in the current language from the stored data."""
        data = getattr(self, "_data", None)
        if data is None or not self.is_mounted:
            return
        language = self._language
        self._render_attention(data)
        self.query_one("#dashboard-attention-mode", Static).update(
            self._attention_mode(data, language=language)
        )
        self.query_one("#dashboard-offline", Button).set_class(not self._online, "-on")
        self.query_one("#dashboard-online", Button).set_class(self._online, "-on")
        self.query_one("#dashboard-details", Fold).set_summary(
            self._checks_summary(data)
        )
        self._paint_context()
        self.query_one("#dashboard-summary", Static).update(
            _render_summary(data, online=self._online, language=language)
        )
        if self._banner is not None:
            self.query_one("#brand-info", Static).update(
                _render_banner(self._banner, language)
            )

    def on_screen_resume(self) -> None:
        self.sync_language()

    def _render_menu(self) -> None:
        ConsoleShell.sync_language(self)
        for button_id, key in (
            ("dashboard-offline", "offline"),
            ("dashboard-online", "online"),
        ):
            button = self.query_one(f"#{button_id}", Button)
            button.label = i18n.ui(self._language, key)
            button.refresh(layout=True)

    @staticmethod
    def _attention_mode(data: DashboardData, *, language: str = "ru") -> str:
        """The checks the report skipped; the mode itself is on the Офлайн/Онлайн switch beside."""
        word = "skipped" if language == "en" else "пропущено"
        return f"{icons.STATUS_ICONS['skipped']} {word}: {data.skipped}"

    def _publish_counts(self, data: DashboardData) -> None:
        """Share the counters with the top bar and the menu badges with every shell screen."""
        setattr(
            self.app, "health_counts", (data.ok, data.warn, data.fail, data.skipped)
        )
        setattr(self.app, "section_badges", section_badges(data))

    def _apply(
        self,
        snapshot: HomeSnapshot,
        *,
        online: bool,
        banner: brand.BannerInfo | None = None,
    ) -> None:
        if banner is not None:
            self._banner = banner
        data = _dashboard_data(snapshot)
        self._snapshot, self._data, self._online = snapshot, data, online
        self._publish_counts(data)
        self._repaint()
        self._render_menu()
        self.query_one(TopBar).refresh_status()
        self.translate_now()

    def on_unmount(self) -> None:
        """Отменяет фоновые воркеры при размонтировании экрана."""
        stop = self._stop_events
        self._stop_events = None
        if stop is not None:
            stop()
        self._title_generation += 1
        self.workers.cancel_node(self)

    def action_checks_offline(self) -> None:
        self._refresh_dashboard(online=False)

    def action_checks_online(self) -> None:
        self._refresh_titles()
        self._refresh_dashboard(online=True)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "dashboard-offline":
            self.action_checks_offline()
        elif event.button.id == "dashboard-online":
            self.action_checks_online()
        elif event.button.id in (
            "dashboard-open-project",
            "dashboard-open-project-short",
        ):
            self.action_open_project()

    async def action_update_harness(self) -> None:
        from .update_harness import UpdateHarnessScreen
        from ..app import HarnessConsoleApp

        if isinstance(self.app, HarnessConsoleApp) and self.app.commands_running:
            self.notify("Дождитесь окончания команды", severity="warning")
            return
        screen = UpdateHarnessScreen(self.repo, client=self._home_client)
        await self.app.push_screen(screen, lambda _result: self._refresh_dashboard())

    async def open_section(self, index: int) -> None:
        await self.action_open_section(index)

    async def action_open_section(self, index: int) -> None:
        name = SECTIONS[index]
        menu = self.query_one("#section-menu", ListView)
        menu.index = self.menu_position(name)
        menu.focus()
        await self._open_section(name)

    def action_open_project(self) -> None:
        from .project_setup import ProjectSetupScreen
        from ..app import HarnessConsoleApp

        if isinstance(self.app, HarnessConsoleApp) and self.app.commands_running:
            self.notify("Дождитесь окончания команды", severity="warning")
            return

        def selected(repo: Path | None) -> None:
            if repo is not None and isinstance(self.app, HarnessConsoleApp):
                self.app.activate_project(repo)

        self.app.push_screen(
            ProjectSetupScreen(
                self.repo, command_runner=self._command_runner, client=self._home_client
            ),
            selected,
        )

    def _refresh_dashboard(self, *, online: bool = False) -> None:
        attention = self.query_one("#dashboard-attention", Static)
        summary = self.query_one("#dashboard-summary", Static)
        running = (
            "онлайн-проверки выполняются…" if online else "офлайн-проверки выполняются…"
        )
        attention.update(icons.loading(running))
        attention.display = True
        summary.update(running)

        def work() -> None:
            try:
                snapshot = (
                    self._home_client.home(online=True)
                    if online
                    else self._home_client.home(force=True)
                )
                banner = self._collect_banner(self.repo)
            except Exception as exc:
                # An unhandled worker error would exit the whole TUI; show it in the screen instead.
                text = f"проверки не выполнены: {escape(repr(exc))}"

                def show_error() -> None:
                    attention.update(f"[{_color('fail')}]{text}[/]")
                    attention.display = True
                    summary.update(text)

                call_from_worker(self, show_error)
                return
            call_from_worker(
                self,
                lambda: self._apply(snapshot, online=online, banner=banner),
            )

        self.run_worker(work, thread=True, exclusive=True, group="dashboard-health")

    async def _open_section(self, name: str) -> None:
        if name == "Open project":
            self.action_open_project()
            return
        if name == "Update Harness":
            await self.action_update_harness()
            return
        open_screen = self._sections.get(name)
        if open_screen is None:
            return
        if name == CONFIGURATION_SECTION:
            self.app.push_screen(
                open_screen(), lambda _result: self._refresh_dashboard()
            )
        else:
            self.app.push_screen(open_screen())

    async def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id == "home-sessions" and event.item.name:
            from .worker_observation import WorkerObservationScreen

            self.app.push_screen(WorkerObservationScreen(self.repo, event.item.name))

    def _diagnostics(self) -> Screen[None]:
        from .diagnostics import DiagnosticsScreen

        return DiagnosticsScreen(self.repo, client=self._home_client)

    def _harness(self) -> Screen[None]:
        from .harness import HarnessScreen

        return HarnessScreen(self.repo, client=self._home_client)

    def _orchestration(self) -> Screen[None]:
        from .orchestration import OrchestrationScreen

        return OrchestrationScreen(
            self.repo, client=self._home_client, command_runner=self._command_runner
        )

    def _reports(self) -> Screen[None]:
        from .reports import ReportsScreen

        return ReportsScreen(self.repo, self._home_client)

    def _repo_map(self) -> Screen[None]:
        from .repo_map import RepoMapScreen

        return RepoMapScreen(
            self.repo, client=self._home_client, command_runner=self._command_runner
        )

    def _configuration(self) -> Screen[None]:
        from .configuration import ConfigurationScreen

        return ConfigurationScreen(self.repo, client=self._home_client)

    def _board(self) -> Screen[None]:
        from .board import BoardScreen

        return BoardScreen(self.repo, self._home_client)

    def _activity(self) -> Screen[None]:
        from .worker_observation import WorkerObservationScreen

        return WorkerObservationScreen(self.repo)

    def _publish(self) -> Screen[None]:
        from .publish import PublishScreen

        return PublishScreen(self.repo, self._home_client)

    def _help(self) -> Screen[None]:
        from .help import HelpScreen

        return HelpScreen(self._home_client)
