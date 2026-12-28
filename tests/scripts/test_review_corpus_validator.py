"""Валидатор корпуса Review benchmark (benchmarks/review_benchmark, ADR 0055, issue #1632).

Маленький корпус строится в `tmp_path`: один валидный Python-кейс, затем брак по одному признаку.
Проверяется код диагностики, а не только ненулевой выход: без .NET SDK ненулевой код даёт и
валидный корпус с C#-парами.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from benchmarks.review_benchmark import cli
from benchmarks.review_benchmark.corpus import case_sha256
from benchmarks.review_benchmark.programs import Toolchains, detect_toolchains
from benchmarks.review_benchmark.validator import CorpusReport, validate_corpus

pytestmark = pytest.mark.skipif(
    sys.platform == "win32", reason="the corpus programs run on POSIX hosts only"
)

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_CORPUS = ROOT / "benchmarks" / "review-corpus"
PYTHON_ONLY = Toolchains(python=sys.executable, dotnet=None)

CORRECT = "def last_index(size: int) -> int:\n    return size - 1\n"
FAULTY = "def last_index(size: int) -> int:\n    return size\n"
ORACLE = """\
from invariant import violated
from positions import last_index

if last_index(3) != 2:
    violated("last-index-in-range", f"last_index(3) is {last_index(3)}")
"""

Json = dict[str, object]


def case_document(case_id: str) -> Json:
    """`case.json` of the small fixture case."""
    return {
        "case_id": case_id,
        "language": "python",
        "category": "boundary-condition",
        "origin": "synthetic",
        "invariants": [
            {"invariant_id": "last-index-in-range", "statement": "The index is below the size."},
            {"invariant_id": "size-not-changed", "statement": "The size is only read."},
        ],
        "label": {
            "invariant_id": "last-index-in-range",
            "file": "positions.py",
            "symbol": "last_index",
            "lines": [2, 2],
        },
        "oracle": {"expected_failure_pattern": r"last_index\(3\) is 3", "timeout_seconds": 20},
    }


class CorpusFixture:
    """A one-case corpus on disk; `seal` recomputes the hash after a deliberate edit."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.case = root / "calibration" / "py-001"
        for version, code in (("faulty", FAULTY), ("correct", CORRECT)):
            (self.case / version).mkdir(parents=True)
            (self.case / version / "positions.py").write_text(code, encoding="utf-8")
        (self.case / "oracle").mkdir()
        (self.case / "oracle" / "oracle.py").write_text(ORACLE, encoding="utf-8")
        (self.case / "brief.md").write_text("Return the last index.\n", encoding="utf-8")
        self.document = case_document("py-001")
        self.manifest: Json = {
            "schema": "review-corpus-manifest.v1",
            "corpus_version": "1.0.0",
            "split": "calibration",
        }
        self.entry: Json = {
            "case_id": "py-001",
            "path": "calibration/py-001",
            "language": "python",
            "category": "boundary-condition",
            "origin": "synthetic",
            "reviewed_by": "lotsmanova",
            "reviewed_at": "2026-12-28",
        }
        self.seal()

    def seal(self) -> None:
        (self.case / "case.json").write_text(json.dumps(self.document), encoding="utf-8")
        self.entry["sha256"] = case_sha256(self.case)
        self.write_manifest()

    def write_manifest(self) -> None:
        text = json.dumps({**self.manifest, "cases": [self.entry]})
        (self.root / "manifest.v1.json").write_text(text, encoding="utf-8")


@pytest.fixture
def corpus(tmp_path: Path) -> CorpusFixture:
    return CorpusFixture(tmp_path / "corpus")


def codes(report: CorpusReport) -> set[str]:
    return {item.code for item in report.diagnostics}


def test_a_valid_case_is_verified_by_running_both_versions(corpus: CorpusFixture) -> None:
    report = validate_corpus(corpus.root, PYTHON_ONLY)

    assert report.diagnostics == ()
    assert report.statuses == {"py-001": "verified"}
    assert report.exit_code == 0


def set_wrong_pattern(corpus: CorpusFixture) -> None:
    corpus.document["oracle"] = {
        "expected_failure_pattern": "another failure",
        "timeout_seconds": 20,
    }
    corpus.seal()


def drop_reviewer(corpus: CorpusFixture) -> None:
    del corpus.entry["reviewed_by"]
    corpus.write_manifest()


def publish_holdout(corpus: CorpusFixture) -> None:
    corpus.manifest["split"] = "holdout"
    corpus.write_manifest()


@pytest.mark.parametrize(
    ("spoil", "code"),
    [
        (set_wrong_pattern, "oracle-pattern-mismatch"),
        (drop_reviewer, "reviewer-signature-missing"),
        (publish_holdout, "holdout-in-public-corpus"),
    ],
)
def test_a_defective_corpus_is_rejected_with_its_own_code(
    corpus: CorpusFixture,
    spoil: Callable[[CorpusFixture], None],
    code: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    spoil(corpus)

    assert codes(validate_corpus(corpus.root, PYTHON_ONLY)) == {code}
    assert cli.main(["validate", "--corpus-dir", str(corpus.root)]) == 1
    assert code in capsys.readouterr().out


def test_a_holdout_directory_next_to_calibration_is_rejected(corpus: CorpusFixture) -> None:
    (corpus.root / "holdout").mkdir()

    assert "holdout-in-public-corpus" in codes(validate_corpus(corpus.root, PYTHON_ONLY))


def write_file(version: str, name: str, text: str) -> Callable[[CorpusFixture], None]:
    def spoil(corpus: CorpusFixture) -> None:
        (corpus.case / version / name).write_text(text, encoding="utf-8")
        corpus.seal()

    return spoil


def edit_without_seal(corpus: CorpusFixture) -> None:
    (corpus.case / "brief.md").write_text("Another task.\n", encoding="utf-8")


def set_version(corpus: CorpusFixture) -> None:
    corpus.manifest["corpus_version"] = "1.0"
    corpus.write_manifest()


def keep_one_invariant(corpus: CorpusFixture) -> None:
    invariants = corpus.document["invariants"]
    assert isinstance(invariants, list)
    corpus.document["invariants"] = invariants[:1]
    corpus.seal()


def move_label(corpus: CorpusFixture) -> None:
    label = corpus.document["label"]
    assert isinstance(label, dict)
    corpus.document["label"] = {**label, "lines": [90, 91]}
    corpus.seal()


def add_reserved_file(corpus: CorpusFixture) -> None:
    for version in ("faulty", "correct"):
        (corpus.case / version / "repro.py").write_text("", encoding="utf-8")
    corpus.seal()


def add_unlisted_case(corpus: CorpusFixture) -> None:
    (corpus.root / "calibration" / "py-002").mkdir()


@pytest.mark.parametrize(
    ("spoil", "code"),
    [
        (edit_without_seal, "case-hash-mismatch"),
        (set_version, "manifest-invalid"),
        (keep_one_invariant, "case-schema-invalid"),
        (move_label, "label-invalid"),
        (add_reserved_file, "case-files-invalid"),
        (add_unlisted_case, "case-unlisted"),
        (write_file("faulty", "extra.py", ""), "case-files-invalid"),
        (write_file("faulty", "positions.py", FAULTY + "# BUG here\n"), "case-leak"),
        (write_file("faulty", "positions.py", CORRECT), "oracle-not-failing"),
        (write_file("correct", "positions.py", FAULTY), "correct-version-fails"),
        # An import or syntax error is never the defect the oracle looks for.
        (write_file("faulty", "positions.py", "import absent_module\n\n"), "oracle-error"),
        (write_file("faulty", "positions.py", "def last_index(\n    x\n"), "build-failed"),
    ],
)
def test_each_defect_has_a_diagnostic(
    corpus: CorpusFixture, spoil: Callable[[CorpusFixture], None], code: str
) -> None:
    if code == "oracle-error":
        # The label must stay valid so that only the import error is left.
        corpus.document["label"] = {
            "invariant_id": "last-index-in-range",
            "file": "positions.py",
            "symbol": "absent_module",
            "lines": [1, 1],
        }
    spoil(corpus)

    report = validate_corpus(corpus.root, PYTHON_ONLY)

    assert code in codes(report)
    assert report.exit_code == 1


@pytest.mark.parametrize("origin", ["synthetic", "anonymized-regression", "survived-mutant"])
def test_every_origin_of_the_protocol_is_accepted(corpus: CorpusFixture, origin: str) -> None:
    corpus.document["origin"] = corpus.entry["origin"] = origin
    corpus.seal()

    assert validate_corpus(corpus.root, PYTHON_ONLY).exit_code == 0


def test_a_hung_oracle_is_a_timeout(corpus: CorpusFixture) -> None:
    corpus.document["oracle"] = {"expected_failure_pattern": "x", "timeout_seconds": 1}
    (corpus.case / "oracle" / "oracle.py").write_text(
        "import time\ntime.sleep(60)\n", encoding="utf-8"
    )
    corpus.seal()

    assert "oracle-timeout" in codes(validate_corpus(corpus.root, PYTHON_ONLY))


def test_a_holdout_directory_inside_the_repository_is_refused(
    capsys: pytest.CaptureFixture[str],
) -> None:
    inside = str(PUBLIC_CORPUS)

    assert cli.main(["validate", "--holdout-dir", inside]) == 2
    assert "outside the repository" in capsys.readouterr().err


def test_the_python_pairs_of_the_public_corpus_are_valid() -> None:
    report = validate_corpus(PUBLIC_CORPUS, detect_toolchains(), languages=("python",))

    assert report.diagnostics == ()
    assert list(report.statuses.values()) == ["verified"] * 8
    assert report.partial
