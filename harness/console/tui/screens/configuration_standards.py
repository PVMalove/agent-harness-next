"""View and safely edit `.harness/standards.json` and jump to `project.json -> standards_rag`."""

from __future__ import annotations

import difflib
import json
from pathlib import Path

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Static, TextArea

from harness.configuration import parse_config_json, reject_secrets
from harness.configuration_store import StaleConfiguration
from harness.standards.config import validate_config as validate_standards_config

from ...kernel import brand
from ..client import ScreenClient
from ..configuration_gateway import ConfigurationGateway, LocalConfiguration
from ..shell import SHELL_CSS, ConsoleShell, SectionCard
from ..widgets import ComposedPage
from .commands import call_from_worker
from .configuration import ConfigurationScreen, ConfirmConfiguration


def validate_standards_draft(text: str) -> tuple[dict[str, object] | None, list[str]]:
    """Parse and validate a JSON draft for `.harness/standards.json` without writing."""
    try:
        parsed = parse_config_json(text)
    except ValueError as exc:
        return None, [str(exc)]
    if not isinstance(parsed, dict):
        return None, [".harness/standards.json must be a JSON object"]
    try:
        reject_secrets(parsed)
    except ValueError as exc:
        return None, [str(exc)]
    problems = validate_standards_config(parsed)
    if problems:
        return None, list(problems)
    return parsed, []


def standards_diff(before: dict[str, object], after: dict[str, object]) -> str:
    """Unified diff between the served `.harness/standards.json` document and the draft."""
    old_lines = json.dumps(
        before, indent=2, ensure_ascii=False, sort_keys=True
    ).splitlines()
    new_lines = json.dumps(
        after, indent=2, ensure_ascii=False, sort_keys=True
    ).splitlines()
    diff = list(
        difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile=".harness/standards.json (current)",
            tofile=".harness/standards.json (draft)",
            lineterm="",
        )
    )
    return "\n".join(diff) if diff else "Изменений нет."


def standards_rag_summary(project_document: dict[str, object] | None) -> str:
    """Compact summary of `project.json -> standards_rag` for the standards screen."""
    raw = (
        project_document.get("standards_rag")
        if isinstance(project_document, dict)
        else None
    )
    if not isinstance(raw, dict):
        return "используются значения по умолчанию"
    return (
        f"enabled={raw.get('enabled', False)} · top_k={raw.get('top_k', 5)} · "
        f"min_recall_at_5={raw.get('min_recall_at_5', 0.0)} · "
        f"max_noise_ratio={raw.get('max_noise_ratio', 1.0)}"
    )


class ConfigurationStandardsScreen(ConsoleShell):
    """TUI screen for inspecting and safely editing `.harness/standards.json`."""

    SECTION = "Configuration"
    CRUMBS = "Главная › Настройка › standards.json"
    NARROW_FOOTER_KEYS = ("escape", "f2")
    IS_SECTION_ROOT = False
    CSS = SHELL_CSS + brand.shell_css("""
    ConfigurationStandardsScreen #standards-page { width: 100%; height: 1fr; padding: 0 2; }
    ConfigurationStandardsScreen #standards-scroll { width: 100%; height: 1fr; overflow-x: hidden; }
    ConfigurationStandardsScreen Static { height: auto; }
    ConfigurationStandardsScreen #standards-editor { height: 16; }
    ConfigurationStandardsScreen .actions { height: auto; }
    ConfigurationStandardsScreen #standards-diff { height: auto; }
    ConfigurationStandardsScreen #standards-status { color: $text-muted; }
    """)

    def __init__(
        self,
        repo: Path,
        gateway: ConfigurationGateway | None = None,
        *,
        client: ScreenClient | None = None,
    ) -> None:
        super().__init__()
        self.repo = repo
        self._client = client
        self._gateway = LocalConfiguration(repo) if gateway is None else gateway
        self._expected = ""
        self._current: dict[str, object] = {}
        self._busy = False

    def compose_strip(self) -> ComposeResult:
        yield Static("Проект: " + self.repo.name, id="standards-project", markup=False)

    def compose_content(self) -> ComposeResult:
        yield ComposedPage(self._build_page, id="standards-page")

    def _build_page(self) -> ComposeResult:
        with VerticalScroll(id="standards-scroll"):
            with SectionCard(title=".harness/standards.json", id="standards-overview"):
                yield Static("Загружаю…", id="standards-status", markup=False)
                yield Static("", id="standards-problems", markup=False)
                yield Static("", id="standards-rag-summary", markup=False)
                with Horizontal(classes="actions"):
                    yield Button(
                        "Открыть standards_rag", id="open-standards-rag", compact=True
                    )
                    yield Button("Обновить", id="refresh-standards", compact=True)
            with SectionCard(title="Редактор JSON", id="standards-editor-card"):
                yield TextArea("", language="json", id="standards-editor")
                with Horizontal(classes="actions"):
                    yield Button(
                        "Проверить и показать diff",
                        id="preview-standards",
                        compact=True,
                    )
                    yield Button(
                        "Сохранить…",
                        id="save-standards",
                        variant="warning",
                        compact=True,
                    )
            with SectionCard(title="Проверка и diff", id="standards-diff-card"):
                yield Static("", id="standards-diff", classes="no-i18n", markup=False)

    def on_mount(self) -> None:
        self._load(force=False)

    def _load(self, *, force: bool) -> None:
        def work() -> None:
            try:
                facts = self._gateway.standards_snapshot(force=force)
                config = self._gateway.snapshot(force=force)
                doc = (
                    config.files["project.json"].document
                    if "project.json" in config.files
                    else None
                )
                result: tuple[dict[str, object] | None, str, str] = (
                    facts,
                    standards_rag_summary(doc if isinstance(doc, dict) else None),
                    "",
                )
            except Exception as exc:
                result = (None, "", str(exc) or type(exc).__name__)
            call_from_worker(self, lambda: apply(result))

        def apply(result: tuple[dict[str, object] | None, str, str]) -> None:
            facts, rag_text, error = result
            if error or facts is None:
                self.query_one("#standards-status", Static).update(
                    f"Ошибка чтения: {error or 'пустой снимок'}"
                )
                return
            self._expected = str(facts.get("sha256") or "")
            raw_doc = facts.get("document")
            self._current = dict(raw_doc) if isinstance(raw_doc, dict) else {}
            exists = bool(facts.get("exists"))
            index_exists = bool(facts.get("index_exists"))
            raw_problems = facts.get("problems")
            problems = (
                [str(item) for item in raw_problems]
                if isinstance(raw_problems, list)
                else []
            )
            state = "существует" if exists else "по умолчанию (файл отсутствует)"
            idx = "есть" if index_exists else "нет"
            self.query_one("#standards-status", Static).update(
                f"Состояние: {state} · sha256: {self._expected[:12] or '—'} · индекс: {idx}"
            )
            self.query_one("#standards-problems", Static).update(
                "\n".join(problems) if problems else "Проблем схемы не обнаружено."
            )
            self.query_one("#standards-rag-summary", Static).update(
                f"project.json -> standards_rag: {rag_text}"
            )
            self.query_one("#standards-editor", TextArea).load_text(
                json.dumps(self._current, indent=2, ensure_ascii=False)
            )
            self.query_one("#standards-diff", Static).update("Изменений нет.")

        self.run_worker(work, thread=True, exclusive=True, group="standards-load")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "refresh-standards":
            self._load(force=True)
        elif button_id == "open-standards-rag":
            self.app.push_screen(
                ConfigurationScreen(
                    self.repo,
                    focus=("project.json", ("standards_rag",)),
                    client=self._client,
                )
            )
        elif button_id == "preview-standards":
            self._preview()
        elif button_id == "save-standards":
            self._confirm_save()
        else:
            ConsoleShell.on_button_pressed(self, event)

    def _preview(self) -> tuple[dict[str, object] | None, str]:
        text = self.query_one("#standards-editor", TextArea).text
        document, problems = validate_standards_draft(text)
        if document is None:
            message = "Ошибки проверки:\n" + "\n".join(f"- {item}" for item in problems)
            self.query_one("#standards-diff", Static).update(message)
            return None, message
        diff_text = standards_diff(self._current, document)
        self.query_one("#standards-diff", Static).update(diff_text)
        return document, diff_text

    def _confirm_save(self) -> None:
        if self._busy:
            return
        document, diff_text = self._preview()
        if document is None:
            return
        expected = self._expected

        def on_confirm(confirmed: bool | None) -> None:
            if confirmed:
                self._apply(document, expected)

        self.app.push_screen(
            ConfirmConfiguration(
                f"Записать .harness/standards.json?\nЦель: {self.repo}\n\n{diff_text}"
            ),
            on_confirm,
        )

    def _apply(self, document: dict[str, object], expected: str) -> None:
        self._busy = True

        def work() -> None:
            try:
                message = self._gateway.apply_standards(document, expected)
            except StaleConfiguration as exc:
                message = f"Конфликт версии: {exc}"
            except Exception as exc:
                message = f"Ошибка записи: {exc}"
            call_from_worker(self, lambda: done(message))

        def done(message: str) -> None:
            self._busy = False
            self.query_one("#standards-status", Static).update(message)
            if message.endswith("записан"):
                self._load(force=True)

        self.run_worker(work, thread=True, exclusive=True, group="standards-save")
