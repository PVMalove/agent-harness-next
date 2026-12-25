"""FMEA test-command-usage-error: the wrapped command stops on its own usage error (ADR 0041)."""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import sys
import types
from pathlib import Path

import pytest

from harness.fmea.catalog import find_entry
from harness.fmea.ids import FmeaId

SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "skills/first-party/engineering/qa-gate/scripts/test_summary.py"
)
TOOL = (
    "import argparse, sys\n"
    "parser = argparse.ArgumentParser(prog='tool')\n"
    "parser.add_argument('paths', nargs='*')\n"
    "parser.add_argument('-q', action='store_true')\n"
    "parser.parse_args()\n"
    "print('1 passed in 0.01s')\n"
)


def _load() -> types.ModuleType:
    loader = importlib.machinery.SourceFileLoader(
        "test_summary_usage_under_test", str(SCRIPT)
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


summary = _load()


@pytest.fixture(autouse=True)
def _source_gate_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        summary,
        "_GATE_RUNNER",
        importlib.import_module("harness.gate_runner.gate_runner"),
    )


def test_the_script_literals_match_the_catalog_entry() -> None:
    entry = find_entry(FmeaId.TEST_COMMAND_USAGE_ERROR)
    assert entry is not None
    assert summary.USAGE_FMEA_ID == FmeaId.TEST_COMMAND_USAGE_ERROR.value
    assert summary.USAGE_FMEA_TITLE == entry.title
    assert summary.USAGE_FMEA_RECOVERY == entry.recovery


@pytest.mark.fmea
def test_test_command_usage_error_recovers_after_the_glued_command_is_split(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = tmp_path / "tool.py"
    tool.write_text(TOOL, encoding="utf-8")
    glued = [
        sys.executable,
        str(tool),
        "-q",
        "tests",
        sys.executable,
        "x.py",
        "--check",
    ]

    code = summary.summarize(glued, tmp_path / "logs", 10, 10)
    out = capsys.readouterr().out
    assert code != 0
    assert "Usage error: tool: error: unrecognized arguments: --check" in out
    assert (
        f"FMEA: {FmeaId.TEST_COMMAND_USAGE_ERROR.value} (test-command-usage-error)"
        in out
    )

    code = summary.summarize(
        [sys.executable, str(tool), "-q", "tests"], tmp_path / "logs", 10, 10
    )
    out = capsys.readouterr().out
    assert code == 0
    assert "FMEA:" not in out


def test_an_ordinary_failure_carries_no_usage_fmea(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code = summary.summarize(
        [sys.executable, "-c", "print('1 failed in 0.01s'); raise SystemExit(1)"],
        tmp_path / "logs",
        10,
        10,
    )
    assert code == 1
    assert "FMEA:" not in capsys.readouterr().out
