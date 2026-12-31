"""Every hook reason_code has exactly one FMEA decision (ADR 0041, issue #1036)."""

from __future__ import annotations

from pathlib import Path

from harness.fmea.catalog import find_entry, load_catalog
from harness.fmea.hooks import HOOK_FAILURE_MODES, NO_RECOVERY
from scripts import fmea_catalog
from tests.core.hooks.support import rule_module

HOOKS = Path(__file__).resolve().parents[2] / "harness" / "project" / "hooks"


def test_every_reason_code_has_exactly_one_decision() -> None:
    reasons = set(rule_module("guard_rules").REASON_CODES)

    assert set(HOOK_FAILURE_MODES) | set(NO_RECOVERY) == reasons
    assert not set(HOOK_FAILURE_MODES) & set(NO_RECOVERY)


def test_every_no_recovery_decision_states_its_reason() -> None:
    assert NO_RECOVERY
    assert all(reason.strip() for reason in NO_RECOVERY.values())


def test_every_analysed_failure_mode_is_a_filled_catalog_entry() -> None:
    assert HOOK_FAILURE_MODES
    for reason, fmea_id in HOOK_FAILURE_MODES.items():
        entry = find_entry(fmea_id)
        assert entry is not None, reason
        assert entry.recovery.strip(), reason


def test_the_installed_hook_table_matches_the_decisions() -> None:
    hook_fmea = rule_module("hook_fmea").HOOK_FMEA

    assert list(hook_fmea) == list(HOOK_FAILURE_MODES)
    assert hook_fmea == {
        reason: (str(fmea_id), entry.title, entry.recovery)
        for reason, fmea_id in HOOK_FAILURE_MODES.items()
        if (entry := find_entry(fmea_id)) is not None
    }
    expected = fmea_catalog.render_hook_module(load_catalog(), HOOK_FAILURE_MODES)
    assert (HOOKS / "hook_fmea.py").read_text(encoding="utf-8") == expected
