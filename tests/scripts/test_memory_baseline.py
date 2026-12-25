"""scripts/memory_baseline.py: the FTS5 baseline follows its pinned snapshot (#1311)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from scripts import memory_baseline

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A copy of the baseline files, their snapshots and the live sources they measure."""
    for relative in (
        memory_baseline.BASELINE,
        memory_baseline.INITIAL,
        memory_baseline.CURRENT_CORPUS,
        memory_baseline.INITIAL_CORPUS,
    ):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    for path in memory_baseline.live_corpus(ROOT):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, target)
    return tmp_path


def _json(root: Path, relative: Path) -> dict[str, object]:
    value = json.loads((root / relative).read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def test_the_committed_snapshot_matches_the_baseline_hashes() -> None:
    snapshot = _json(ROOT, memory_baseline.CURRENT_CORPUS)
    hashes = _json(ROOT, memory_baseline.BASELINE)["source_hashes"]
    assert isinstance(hashes, dict)
    assert {
        path: memory_baseline.sha256(str(text)) for path, text in snapshot.items()
    } == hashes


def test_a_live_edit_leaves_the_baseline_alone_until_refresh(project: Path) -> None:
    before = (project / memory_baseline.BASELINE).read_bytes()
    context = project / "CONTEXT.md"
    context.write_bytes(context.read_bytes() + b"\nA new glossary line.\n")

    assert memory_baseline.stale_sources(project) == ["CONTEXT.md"]
    assert (project / memory_baseline.BASELINE).read_bytes() == before

    summary = memory_baseline.refresh(project)

    baseline = _json(project, memory_baseline.BASELINE)
    assert summary["changed"] is True
    assert baseline["version"] == _json(ROOT, memory_baseline.BASELINE)["version"] + 1  # type: ignore[operator]
    assert baseline["source_hashes"]["CONTEXT.md"] == memory_baseline.sha256(  # type: ignore[index]
        context.read_bytes().decode("utf-8")
    )
    assert baseline["report"]["gate_passed"] is True  # type: ignore[index]
    assert memory_baseline.stale_sources(project) == []
    # The original CONTEXT.md bytes were archived long ago: the initial corpus stays as it was.
    assert (project / memory_baseline.INITIAL_CORPUS).read_bytes() == (
        ROOT / memory_baseline.INITIAL_CORPUS
    ).read_bytes()


def test_refresh_archives_the_original_bytes_the_initial_baseline_needs(
    project: Path,
) -> None:
    archive = _json(project, memory_baseline.INITIAL_CORPUS)
    initial = _json(project, memory_baseline.INITIAL)["source_hashes"]
    assert isinstance(initial, dict)
    path = next(path for path in sorted(initial) if path not in archive)
    original = (project / path).read_text(encoding="utf-8")
    (project / path).write_text(original + "\nAmended.\n", encoding="utf-8")

    summary = memory_baseline.refresh(project)

    assert summary["archived_initial_sources"] == [path]
    assert _json(project, memory_baseline.INITIAL_CORPUS)[path] == original
    assert (project / memory_baseline.INITIAL).read_bytes() == (
        ROOT / memory_baseline.INITIAL
    ).read_bytes()


def test_refresh_refuses_to_record_a_failed_gate(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = (project / memory_baseline.BASELINE).read_bytes()
    monkeypatch.setattr(
        memory_baseline, "evaluate", lambda corpus: {"gate_passed": False}
    )

    with pytest.raises(memory_baseline.BaselineError, match="quality gate"):
        memory_baseline.refresh(project)

    assert (project / memory_baseline.BASELINE).read_bytes() == before
