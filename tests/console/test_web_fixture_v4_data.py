"""The fixtures the web parsers of the v4 data replies read have the key shape the server
collectors produce, so a changed payload fails here before a parser silently refuses it."""

from __future__ import annotations

from pathlib import Path

import pytest

from harness.console.backend.infrastructure.batch_git import (
    read_batch_commits,
    read_context_map,
)
from harness.console.kernel.fmea_snapshot import collect_fmea
from harness.console.kernel.skill_profiles_snapshot import collect_skill_profiles

from . import test_console_batch_commits as batch_commits
from . import test_console_context_map as context_map
from . import test_console_fmea_snapshot as fmea_snapshot
from . import test_console_skill_profiles_snapshot as skill_profiles
from tests.console._label_helpers import load_fixture as _fixture

FIXTURES = Path(__file__).resolve().parents[1] / "web" / "fixtures"
# Objects keyed by data (a skill name, a runtime, a source kind), not by the payload's fields.
DATA_KEYED = frozenset({"document", "tokens", "hidden", "by_kind", "base", "seeds"})


def _shape(value: object) -> object:
    """The keys of every object, the shape of the first item of every non-empty list."""
    if isinstance(value, dict):
        return {
            key: None if key in DATA_KEYED else _shape(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_shape(value[0])] if value else []
    return None


def test_the_fmea_fixture_has_the_shape_of_the_collector(tmp_path: Path) -> None:
    fmea_snapshot.write_journal(
        tmp_path, [fmea_snapshot.hook_trigger("2026-12-09T10:00:00+00:00")]
    )

    assert _shape(_fixture("fmea-snapshot.json")) == _shape(collect_fmea(tmp_path))


def test_the_skill_profiles_fixture_has_the_shape_of_the_collector(
    tmp_path: Path,
) -> None:
    served = collect_skill_profiles(skill_profiles._project(tmp_path))

    assert _shape(_fixture("skill-profiles.json")) == _shape(served)


def test_the_context_map_fixture_has_the_shape_of_the_reader(tmp_path: Path) -> None:
    general = context_map.general_map(["a.py", "b.py", "z.py"])
    served = read_context_map(
        context_map.v5_project(tmp_path),
        context_map.BATCH,
        "",
        general_map=lambda repo, commit: general,
    )

    assert _shape(_fixture("context-map.json")) == _shape(served)


@pytest.mark.real_process
def test_the_batch_commits_fixture_has_the_shape_of_the_reader(tmp_path: Path) -> None:
    repo, _, _ = batch_commits._project(tmp_path)

    served = read_batch_commits(repo, batch_commits.BATCH)

    assert _shape(_fixture("batch-commits.json")) == _shape(served)
