"""Refresh or check the pinned FTS5 memory baseline (#1311).

The golden evaluation reads its corpus from ``tests/memory/fixtures/current-corpus.json``, not
from the live ``CONTEXT.md`` and ADRs, so an edit of the glossary or an ADR never breaks the test.
``refresh`` copies the live sources into that snapshot, keeps the bytes the initial baseline still
needs in ``initial-corpus.json``, re-runs the evaluation and rewrites ``baseline_fts5.json``.
It refuses when the quality gate fails: a retrieval regression is fixed in the code, not recorded.
``--check`` reports whether the snapshot still equals the live sources and changes nothing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MEMORY = Path("tests/memory")
BASELINE = MEMORY / "baseline_fts5.json"
INITIAL = MEMORY / "baseline_fts5_initial.json"
CURRENT_CORPUS = MEMORY / "fixtures/current-corpus.json"
INITIAL_CORPUS = MEMORY / "fixtures/initial-corpus.json"
# The explicit ADR and glossary policy of the measurement (tests/memory/test_build.configure).
POLICY = {
    "memory": {"enabled": True},
    "memory_policy": {
        "source_types": ["adr", "glossary"],
        "allow_paths": ["docs/adr/*.md", "CONTEXT.md"],
        "redact_rules": ["secret=[^\\s]+"],
        "min_similarity": 1,
        "top_k": 5,
        "max_tokens": 1000,
    },
}


class BaselineError(Exception):
    """The baseline cannot be refreshed as asked."""


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise BaselineError(f"{path} is not a JSON object")
    return value


def _write_baseline(path: Path, value: dict[str, object]) -> None:
    path.write_text(
        json.dumps(value, indent=1, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _write_corpus(path: Path, value: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def evaluate(corpus: dict[str, str]) -> dict[str, object]:
    """The FTS5 report of ``corpus`` in an isolated repository with the measurement policy."""
    from harness.memory import build, evaluate_memory

    with tempfile.TemporaryDirectory(prefix="memory-baseline-") as temporary:
        repo = Path(temporary)
        (repo / ".harness").mkdir()
        (repo / ".harness/project.json").write_text(
            json.dumps(POLICY), encoding="utf-8"
        )
        for path, text in corpus.items():
            target = repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text.encode("utf-8"))
        indexed = build(repo)["indexed"]
        if indexed != len(corpus):
            raise BaselineError(f"indexed {indexed} of {len(corpus)} corpus sources")
        return evaluate_memory(repo).to_dict()


def live_corpus(root: Path) -> dict[str, str]:
    """The live sources the baseline measures, read from ``root``."""
    hashes = _load(root / BASELINE)["source_hashes"]
    if not isinstance(hashes, dict):
        raise BaselineError(f"{root / BASELINE}: source_hashes is not a JSON object")
    paths = sorted(hashes)
    return {path: (root / path).read_bytes().decode("utf-8") for path in paths}


def stale_sources(root: Path) -> list[str]:
    """Sources whose live bytes differ from the pinned snapshot."""
    snapshot_path = root / CURRENT_CORPUS
    snapshot = _load(snapshot_path) if snapshot_path.is_file() else {}
    return [
        path for path, text in live_corpus(root).items() if snapshot.get(path) != text
    ]


def refresh(root: Path) -> dict[str, object]:
    """Pin the live sources, re-evaluate them and rewrite the baseline; return a summary."""
    baseline = _load(root / BASELINE)
    live = live_corpus(root)
    snapshot_path = root / CURRENT_CORPUS
    previous: dict[str, object] = (
        _load(snapshot_path) if snapshot_path.is_file() else {}
    )
    archive = _load(root / INITIAL_CORPUS)
    initial_hashes = _load(root / INITIAL)["source_hashes"]
    assert isinstance(initial_hashes, dict)
    archived: list[str] = []
    for path, digest in sorted(initial_hashes.items()):
        if path in archive or sha256(live[path]) == digest:
            continue
        # The initial measurement still needs these bytes: keep them before the snapshot moves.
        old = previous.get(path)
        if not isinstance(old, str) or sha256(old) != digest:
            raise BaselineError(
                f"the initial baseline needs the original bytes of {path}, and neither "
                "initial-corpus.json nor the previous snapshot holds them"
            )
        archive[path] = old
        archived.append(path)
    report = evaluate(live)
    if report.get("gate_passed") is not True:
        raise BaselineError(
            "the live corpus fails the memory quality gate; fix the retrieval regression "
            "instead of recording it in the baseline"
        )
    hashes = {path: sha256(text) for path, text in live.items()}
    changed = hashes != baseline["source_hashes"] or report != baseline["report"]
    if changed:
        baseline["version"] = int(baseline["version"]) + 1  # type: ignore[call-overload]
        baseline["source_hashes"] = hashes
        baseline["report"] = report
        _write_baseline(root / BASELINE, baseline)
    if archived:
        _write_corpus(root / INITIAL_CORPUS, archive)  # type: ignore[arg-type]
    if previous != live:
        _write_corpus(snapshot_path, live)
    return {
        "changed": changed,
        "version": baseline["version"],
        "archived_initial_sources": archived,
        "gate_passed": True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["refresh"], nargs="?", default="refresh")
    parser.add_argument(
        "--check",
        action="store_true",
        help="report sources whose live bytes differ from the snapshot; change nothing",
    )
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    if str(args.root) not in sys.path:
        sys.path.insert(0, str(args.root))
    try:
        if args.check:
            stale = stale_sources(args.root)
            print(json.dumps({"stale_sources": stale}, ensure_ascii=False))
            return 1 if stale else 0
        print(json.dumps(refresh(args.root), ensure_ascii=False))
    except BaselineError as error:
        print(f"memory baseline: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
