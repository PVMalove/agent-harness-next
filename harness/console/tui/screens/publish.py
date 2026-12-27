"""The Publish view from the console server's ledger: the candidate, PR/MR receipt and the
evidence that gates the human handoff. It is read-only: the TUI never creates a PR or merges one;
the browser's «Подготовить PR» is a human action, and the same rule holds here."""

from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, ListItem, ListView, Static

from ...kernel import brand, i18n
from ...kernel.reports import BatchSummary, LedgerView, StageEntry, batch_status
from .. import icons
from ..client import ConsoleClientError, ScreenClient
from ..shell import (
    SHELL_CSS,
    ConsoleShell,
    ElidedPath,
    SectionCard,
    ShellIds,
    fact_table,
)
from ..widgets import LiveDot
from .commands import call_from_worker


def _report_of(stages: list[StageEntry], role: str) -> StageEntry | None:
    return next(
        (stage for stage in stages if stage.role == role and stage.report is not None),
        None,
    )


def _check(stage: StageEntry | None) -> str:
    """A preflight check from a role's report: `ok` only for a completed report, `fail` for any
    other recorded outcome, and `warn` while the report is missing."""
    if stage is None or stage.report is None:
        return "warn"
    return "ok" if stage.report.outcome == "completed" else "fail"


# A batch's PR state as the ledger records it, in the console language with its colour.
_PR_STATES = {
    "found": ("создан", "created", "success"),
    "missing": ("не создан", "not created", "muted"),
    "unknown": ("неизвестно", "unknown", "warning"),
}


def _pr_value(batch: BatchSummary, language: str, *, named: bool = True) -> Text:
    """The PR link when the ledger has one, else the PR state in words, after `PR` when `named`
    (a list row); a `PR` fact row already names it."""
    if batch.pr_url:
        return Text(batch.pr_url, style=brand.PALETTE["primary"])
    ru, en, colour = _PR_STATES.get(
        batch.pr_state, (batch.pr_state, batch.pr_state, "muted")
    )
    word = en if language == "en" else ru
    return Text(f"PR {word}" if named else word, style=brand.PALETTE[colour])


def _candidate(stages: list[StageEntry]) -> str:
    review = _report_of(stages, "code-review") or _report_of(stages, "review")
    if review is None or review.report is None:
        return ""
    value = review.report.report.get("candidate_commit")
    return value if isinstance(value, str) else ""


class PublishScreen(ConsoleShell):
    """Candidate, PR/MR and evidence for the selected batch; all facts are read from the ledger."""

    SECTION = "Publish"
    IS_SECTION_ROOT = True
    CRUMBS = "Главная › Публикация"
    HAS_CONTEXT = False
    NARROW_FOOTER_KEYS = ("escape", "r", "f2")
    AUTO_FOCUS = "#publish-batches"
    IDS = ShellIds(
        navigation="publish-navigation",
        menu="publish-sections",
        content="publish-main",
        breadcrumbs="publish-breadcrumbs",
        toggle="publish-menu",
        body="publish-body",
        context="publish-context",
    )
    BINDINGS = [Binding("r", "refresh", "Обновить")]
    CSS = SHELL_CSS + brand.shell_css("""
    PublishScreen #publish-page { height: 1fr; padding: 0 2; }
    PublishScreen #publish-live { width: 2; height: 1; margin: 0 1; color: $primary; }
    PublishScreen #publish-body { height: 1fr; }
    PublishScreen #publish-list-panel { width: 36; height: 1fr; margin-right: 1; }
    PublishScreen #publish-batches { height: 1fr; border: none; background: transparent; }
    PublishScreen #publish-batches > ListItem { height: auto; padding: 0 1; border-left: solid transparent; }
    PublishScreen #publish-batches > ListItem.-highlight, PublishScreen #publish-batches:focus > ListItem.-highlight { background: $row-highlight; color: $foreground; border-left: solid $selection-edge; }
    PublishScreen #publish-right { width: 1fr; height: 1fr; }
    PublishScreen #publish-right > .section-card { margin-bottom: 1; }
    PublishScreen.-wide #publish-right > .section-card, PublishScreen.-spacious #publish-right > .section-card { margin-bottom: 0; }
    PublishScreen #publish-detail-title { height: auto; text-style: bold; color: $foreground; }
    PublishScreen #publish-detail-meta { height: auto; color: $text-muted; }
    PublishScreen #publish-detail-body { height: auto; }
    PublishScreen #publish-actions { height: auto; margin-top: 1; }
    PublishScreen #publish-actions Button { margin-right: 1; border: round $component-border; }
    PublishScreen #publish-actions Button:hover, PublishScreen #publish-actions Button:focus { border: round $primary; color: $primary; }
    PublishScreen.-narrow #publish-body { layout: vertical; }
    PublishScreen.-narrow #publish-list-panel { width: 100%; height: 10; margin-right: 0; margin-bottom: 1; }
    PublishScreen.-narrow #publish-right { width: 100%; height: auto; }
    """)

    def __init__(self, repo: Path, client: ScreenClient) -> None:
        super().__init__()
        self.repo = repo
        self._client = client
        self._view: LedgerView | None = None
        self._selected: str | None = None
        self._error = ""
        self._busy = False
        self._epoch = 0

    def compose_strip(self) -> ComposeResult:
        yield ElidedPath(str(self.repo))
        yield LiveDot(id="publish-live")
        yield Static(
            "Публикация остаётся человеку: TUI не создаёт PR/MR и не выполняет merge",
            classes="no-i18n",
        )

    def compose_content(self) -> ComposeResult:
        with Vertical(id="publish-page"):
            with Horizontal(id="publish-body"):
                with SectionCard(title="Batch", id="publish-list-panel"):
                    yield ListView(id="publish-batches")
                with VerticalScroll(id="publish-right"):
                    with SectionCard(
                        title="Кандидат на выпуск", id="publish-candidate"
                    ):
                        yield Static("", id="publish-detail-title", markup=False)
                        yield Static("", id="publish-detail-meta", markup=False)
                    with SectionCard(title="Preflight", id="publish-detail"):
                        yield Static("", id="publish-detail-body", markup=False)
                    with SectionCard(title="Решение человека", id="publish-decision"):
                        yield Static("", id="publish-gate", markup=False)
                        with Horizontal(id="publish-actions"):
                            yield Button("Копировать PR", id="publish-copy")
                            yield Button("Обновить", id="publish-refresh")

    def on_mount(self) -> None:
        super().on_mount()
        self._load()

    def _load(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._epoch += 1
        epoch = self._epoch
        self._set_busy(True)
        self._set_title(icons.loading("Читаю ledger…"))
        client = self._client

        def work() -> None:
            try:
                view = client.reports()
            except ConsoleClientError as exc:
                message = str(exc)
                call_from_worker(self, lambda: self._failed(message, epoch))
                return
            call_from_worker(self, lambda: self._loaded(view, epoch))

        self.run_worker(work, thread=True, exclusive=True, group="publish")

    def _set_busy(self, busy: bool) -> None:
        if self.query("#publish-live"):
            self.query_one("#publish-live", LiveDot).display = busy

    def _set_title(self, text: str) -> None:
        if self.query("#publish-detail-title"):
            self.query_one("#publish-detail-title", Static).update(text)

    def _failed(self, message: str, epoch: int) -> None:
        if epoch != self._epoch:
            return
        self._busy = False
        self._error = message
        self._set_busy(False)
        self._show_empty(
            "Ledger не прочитан",
            f"{message}\nr — повторить; если ошибка повторяется, откройте Диагностику.",
        )

    def _show_empty(self, title: str, detail: str) -> None:
        """No batch to show: one line in the list, the reason and the next step on the right, and
        no empty Preflight or decision cards."""
        language = getattr(self.app, "language", "ru")
        listing = self.query_one("#publish-batches", ListView)
        listing.clear()
        listing.extend(
            [
                ListItem(
                    Static(i18n.tr(language, title), classes="board-empty"),
                    disabled=True,
                )
            ]
        )
        self._set_title(i18n.tr(language, title))
        self.query_one("#publish-detail-meta", Static).update(
            i18n.tr_text(language, detail)
        )
        for card in ("#publish-detail", "#publish-decision"):
            self.query_one(card).display = False

    def _loaded(self, view: LedgerView, epoch: int) -> None:
        if epoch != self._epoch:
            return
        self._busy = False
        self._set_busy(False)
        self._view = view
        self._error = view.unavailable or ""
        batches = [batch for batch in view.batches if batch.batch_id]
        if not batches:
            if view.unavailable:
                self._show_empty("Ledger не прочитан", view.unavailable)
            else:
                self._show_empty(
                    "Batch ещё нет",
                    "Публиковать нечего: в ledger нет ни одного batch. Как запустить первый, описано в Справке.",
                )
            return
        for card in ("#publish-detail", "#publish-decision"):
            self.query_one(card).display = True
        listing = self.query_one("#publish-batches", ListView)
        listing.clear()
        listing.extend(
            ListItem(
                Static(self._batch_row(batch), classes="no-i18n", markup=False),
                name=batch.batch_id,
            )
            for batch in batches
        )
        self._select(batches[0].batch_id)

    def _batch_row(self, batch: BatchSummary) -> Text:
        language = getattr(self.app, "language", "ru")
        status = batch_status(batch)
        text = Text()
        text.append(batch.ticket or "—", style=f"bold {brand.PALETTE['primary']}")
        text.append(f"  {icons.render_status(status, language)}\n", style=status.color)
        text.append_text(_pr_value(batch, language))
        return text

    def _select(self, batch_id: str) -> None:
        self._selected = batch_id
        view = self._view
        if view is None:
            return
        batch = next((item for item in view.batches if item.batch_id == batch_id), None)
        if batch is None:
            return
        stages = [stage for stage in view.stages if stage.batch_id == batch_id]
        review = _report_of(stages, "code-review") or _report_of(stages, "review")
        qa = _report_of(stages, "qa")
        publish = _report_of(stages, "publish")
        checks = (
            ("Review", _check(review)),
            ("QA", _check(qa)),
            ("PR", "ok" if batch.pr_url else "warn"),
            ("Publish", _check(publish)),
        )
        self._set_title(f"{batch.ticket or '—'} · {batch.batch_id}")
        language = getattr(self.app, "language", "ru")
        status = batch_status(batch)
        candidate = _candidate(stages)
        muted = brand.PALETTE["muted"]
        meta: list[tuple[str, Text]] = [
            (
                "Состояние",
                Text(icons.render_status(status, language), style=status.color),
            ),
            (
                "Ветка",
                Text(batch.branch, style=brand.PALETTE["primary"])
                if batch.branch
                else Text("—", style=muted),
            ),
            ("PR", _pr_value(batch, language, named=False)),
            (
                "Кандидат",
                Text(candidate, style=brand.PALETTE["foreground"])
                if candidate
                else Text("—", style=muted),
            ),
        ]
        self.query_one("#publish-detail-meta", Static).update(
            fact_table(meta, language)
        )

        passed = sum(state == "ok" for _, state in checks)
        self.query_one("#publish-detail", SectionCard).set_note(
            f"{passed} / {len(checks)}"
        )
        gate = Text()
        failed = [label for label, state in checks if state == "fail"]
        missing = [label for label, state in checks if state == "warn"]
        if failed or missing:
            reasons = [f"не пройден {label}" for label in failed]
            reasons += [f"нет {label}" for label in missing]
            gate.append(
                f"{icons.STATUS_ICONS['fail']} Release Gate: заблокирован — "
                + ", ".join(reasons)
                + "\n",
                style=brand.STATUS_COLORS["fail"],
            )
        else:
            gate.append(
                f"{icons.STATUS_ICONS['ok']} Release Gate: проверки пройдены\n",
                style=brand.STATUS_COLORS["ok"],
            )
        gate.append(
            "TUI не открывает PR и не выполняет merge: решение остаётся человеку.",
            style=brand.PALETTE["muted"],
        )
        self.query_one("#publish-gate", Static).update(gate)
        body = Text()
        outcomes = {"Review": review, "QA": qa, "Publish": publish}
        for label, state in checks:
            body.append(
                f"{icons.STATUS_ICONS[state]} {label}", style=brand.STATUS_COLORS[state]
            )
            stage = outcomes.get(label)
            if stage is not None and stage.report is not None:
                body.append(f" · {stage.report.outcome}", style=brand.PALETTE["muted"])
            body.append("\n")
        self.query_one("#publish-detail-body", Static).update(body)
        button = self.query_one("#publish-copy", Button)
        button.disabled = not bool(batch.pr_url)

    @on(ListView.Highlighted, "#publish-batches")
    def _batch_highlighted(self, event: ListView.Highlighted) -> None:
        event.stop()
        if event.item is not None and event.item.name:
            self._select(event.item.name)

    @on(ListView.Selected, "#publish-batches")
    def _batch_selected(self, event: ListView.Selected) -> None:
        if event.item.name:
            self._select(event.item.name)

    @on(Button.Pressed, "#publish-copy")
    def _copy_pr(self, event: Button.Pressed) -> None:
        batch = next(
            (
                item
                for item in (self._view.batches if self._view else [])
                if item.batch_id == self._selected
            ),
            None,
        )
        if batch is not None and batch.pr_url:
            self.app.copy_to_clipboard(batch.pr_url)
            self.app.notify("PR URL скопирован")

    @on(Button.Pressed, "#publish-refresh")
    def _refresh(self, event: Button.Pressed) -> None:
        event.stop()
        self._load()

    def action_refresh(self) -> None:
        self._load()

    def sync_language(self) -> None:
        if self._view is not None and self._selected is not None:
            self._select(self._selected)
