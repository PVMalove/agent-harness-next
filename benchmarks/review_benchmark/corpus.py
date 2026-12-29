"""The review corpus on disk: its schema, content hashes and static checks (ADR 0055).

`<root>/manifest.v1.json` lists the cases of one split; `<root>/<split>/<case_id>/` holds
`case.json`, `brief.md`, `faulty/`, `correct/` and `oracle/`. This layer never executes a case.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import fields
from .fields import FieldError

MANIFEST_NAME = "manifest.v1.json"
MANIFEST_SCHEMA = "review-corpus-manifest.v1"
CALIBRATION = "calibration"
HOLDOUT = "holdout"
SPLITS = (CALIBRATION, HOLDOUT)
LANGUAGES = ("python", "csharp")
CATEGORIES = (
    "boundary-condition",
    "state-invariant",
    "empty-invalid-data",
    "duplicate-idempotency",
)
ORIGINS = ("synthetic", "anonymized-regression", "survived-mutant")
FAULTY = "faulty"
CORRECT = "correct"
VERSIONS = (FAULTY, CORRECT)
ORACLE_NAMES = {"python": "oracle.py", "csharp": "Oracle.cs"}
SUFFIXES = {"python": ".py", "csharp": ".cs"}

_SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
_CASE_ID = re.compile(r"[a-z]{2}-\d{3}")
_ENTRY_KEYS = frozenset(
    {"case_id", "path", "sha256", "language", "category", "origin", "reviewed_by", "reviewed_at"}
)
_SIGNATURE_KEYS = ("reviewed_by", "reviewed_at")
_CASE_KEYS = frozenset(
    {"case_id", "language", "category", "origin", "invariants", "label", "oracle"}
)
_LAYOUT = {"case.json", "brief.md", FAULTY, CORRECT, "oracle"}
# Names the runner itself writes next to the candidate code.
_RESERVED = re.compile(
    r"(repro|oracle|invariant|guard)\..*|brief\.md|case\.csproj|nuget\.config|test_.*\.py", re.I
)
# Words that would tell a reviewer which version it reads.
_LEAK = re.compile(r"\b(bug|fixme|faulty|correct|oracle)\b", re.I)


@dataclass(frozen=True)
class Diagnostic:
    """One problem of a corpus; `code` is the stable part."""

    code: str
    message: str
    case_id: str | None = None

    def __str__(self) -> str:
        return f"{self.code}: {self.case_id or 'corpus'}: {self.message}"


@dataclass(frozen=True)
class Label:
    """Where the defect of the faulty version is."""

    invariant_id: str
    file: str
    symbol: str
    lines: tuple[int, int]

    def to_json(self) -> dict[str, object]:
        """The JSON form used by `case.json` and `run.json`."""
        return {
            "invariant_id": self.invariant_id,
            "file": self.file,
            "symbol": self.symbol,
            "lines": list(self.lines),
        }


@dataclass(frozen=True)
class Case:
    """One pair of the corpus."""

    case_id: str
    path: Path
    sha256: str
    language: str
    category: str
    origin: str
    invariants: tuple[tuple[str, str], ...]
    label: Label
    expected_failure_pattern: str
    timeout_seconds: int

    def version_files(self, version: str) -> dict[str, bytes]:
        """The candidate files of one version by their relative POSIX path."""
        return _tree(self.path / version)

    @property
    def oracle(self) -> Path:
        """The oracle program of the case."""
        return self.path / "oracle" / ORACLE_NAMES[self.language]

    @property
    def brief(self) -> str:
        """The task text the reviewer reads."""
        return (self.path / "brief.md").read_text(encoding="utf-8")


@dataclass(frozen=True)
class Corpus:
    """The cases of one split that passed the static layer."""

    root: Path
    version: str
    split: str
    manifest_sha256: str
    cases: tuple[Case, ...]


def _tree(directory: Path) -> dict[str, bytes]:
    """Every file below `directory`; a symlink is refused, it could point outside the case."""
    result: dict[str, bytes] = {}
    for path in sorted(directory.rglob("*")):
        if path.is_symlink():
            raise fields.refuse(path.name, "must not be a symlink")
        if path.is_file():
            result[path.relative_to(directory).as_posix()] = path.read_bytes()
    return result


def case_sha256(directory: Path) -> str:
    """The hash of a case: its sorted (POSIX path, sha256 of the bytes) pairs."""
    lines = [
        f"{name}\0{hashlib.sha256(content).hexdigest()}\n"
        for name, content in sorted(_tree(directory).items())
    ]
    return fields.sha256_text("".join(lines))


def parse_label(value: object, where: str) -> Label:
    """Validate a label object."""
    data = fields.obj(value, where, frozenset({"invariant_id", "file", "symbol", "lines"}))
    lines = [
        fields.integer(item, f"{where}.lines[]", 1)
        for item in fields.items(data["lines"], f"{where}.lines")
    ]
    if len(lines) != 2 or lines[0] > lines[1]:
        raise fields.refuse(f"{where}.lines", "must be [first, last]")
    return Label(
        fields.text(data["invariant_id"], f"{where}.invariant_id"),
        fields.text(data["file"], f"{where}.file"),
        fields.text(data["symbol"], f"{where}.symbol"),
        (lines[0], lines[1]),
    )


def _parse_case(directory: Path, entry: Mapping[str, object]) -> Case:
    data = fields.obj(fields.read_json(directory / "case.json", "case.json"), "case", _CASE_KEYS)
    for key in ("case_id", "language", "category", "origin"):
        if data[key] != entry[key]:
            raise fields.refuse(f"case.{key}", "differs from the manifest")
    invariants = tuple(
        (
            fields.text(item["invariant_id"], "case.invariants[].invariant_id"),
            fields.text(item["statement"], "case.invariants[].statement"),
        )
        for item in (
            fields.obj(value, "case.invariants[]", frozenset({"invariant_id", "statement"}))
            for value in fields.items(data["invariants"], "case.invariants")
        )
    )
    if len({name for name, _ in invariants}) != len(invariants) or len(invariants) < 2:
        raise fields.refuse(
            "case.invariants", "must hold two or more distinct invariants: one gives the answer"
        )
    oracle = fields.obj(
        data["oracle"], "case.oracle", frozenset({"expected_failure_pattern", "timeout_seconds"})
    )
    pattern = fields.text(oracle["expected_failure_pattern"], "case.oracle.expected_failure_pattern")
    try:
        re.compile(pattern)
    except re.error as exc:
        raise fields.refuse("case.oracle.expected_failure_pattern", str(exc)) from exc
    return Case(
        case_id=fields.text(data["case_id"], "case.case_id"),
        path=directory,
        sha256=fields.digest(entry["sha256"], "cases[].sha256"),
        language=fields.member(data["language"], "case.language", LANGUAGES),
        category=fields.member(data["category"], "case.category", CATEGORIES),
        origin=fields.member(data["origin"], "case.origin", ORIGINS),
        invariants=invariants,
        label=parse_label(data["label"], "case.label"),
        expected_failure_pattern=pattern,
        timeout_seconds=fields.integer(
            oracle["timeout_seconds"], "case.oracle.timeout_seconds", 1
        ),
    )


def _file_problems(case: Case) -> list[str]:
    """Problems of the case layout and of its candidate files."""
    layout = {path.name for path in case.path.iterdir()}
    if layout != _LAYOUT:
        return [f"the case directory must hold exactly {sorted(_LAYOUT)}, found {sorted(layout)}"]
    problems = []
    if set(_tree(case.path / "oracle")) != {ORACLE_NAMES[case.language]}:
        problems.append(f"oracle/ must hold exactly {ORACLE_NAMES[case.language]}")
    faulty, correct = (set(case.version_files(version)) for version in VERSIONS)
    if faulty != correct or not faulty:
        problems.append("both versions must hold the same non-empty set of files")
    for name in sorted(faulty | correct):
        if _RESERVED.fullmatch(name.rsplit("/", 1)[-1]):
            problems.append(f"{name}: the name is reserved")
        if not name.endswith(SUFFIXES[case.language]):
            problems.append(f"{name}: is not a {case.language} file")
    return problems


def _leaks(case: Case) -> list[str]:
    sources = {"brief.md": case.brief}
    for version in VERSIONS:
        for name, content in case.version_files(version).items():
            sources[f"{version}/{name}"] = content.decode("utf-8")
    for invariant_id, statement in case.invariants:
        sources[f"invariant {invariant_id}"] = f"{invariant_id} {statement}"
    return [
        f"{name}: the word {match.group()!r} hints at the answer"
        for name, content in sources.items()
        if (match := _LEAK.search(content))
    ]


def _label_problems(case: Case) -> list[str]:
    label = case.label
    problems = []
    if label.invariant_id not in dict(case.invariants):
        problems.append(f"unknown invariant {label.invariant_id}")
    content = case.version_files(FAULTY).get(label.file)
    if content is None:
        return [*problems, f"no file {label.file}"]
    source = content.decode("utf-8")
    if label.symbol.rsplit(".", 1)[-1] not in source:
        problems.append(f"no symbol {label.symbol} in {label.file}")
    if label.lines[1] > len(source.splitlines()):
        problems.append(f"{label.file} has no line {label.lines[1]}")
    return problems


def _load_case(root: Path, split: str, value: object) -> tuple[Case | None, list[Diagnostic]]:
    """One manifest entry: the case, or the reasons why it is not usable."""
    signature = frozenset(_SIGNATURE_KEYS)
    entry = fields.obj(value, "cases[]", _ENTRY_KEYS - signature, signature)
    case_id = fields.text(entry["case_id"], "cases[].case_id")

    def found(code: str, message: str) -> Diagnostic:
        return Diagnostic(code, message, case_id)

    if _CASE_ID.fullmatch(case_id) is None or entry["path"] != f"{split}/{case_id}":
        return None, [
            found("manifest-invalid", f"case_id must be like py-001, path must be {split}/<case_id>")
        ]
    problems: list[Diagnostic] = []
    try:
        fields.text(entry.get("reviewed_by"), "reviewed_by")
        fields.day(entry.get("reviewed_at"), "reviewed_at")
    except FieldError as exc:
        problems.append(found("reviewer-signature-missing", exc.message))
    directory = root / split / case_id
    try:
        actual = case_sha256(directory)
        if actual != entry["sha256"]:
            problems.append(found("case-hash-mismatch", f"the content has sha256 {actual}"))
        case = _parse_case(directory, entry)
    except FieldError as exc:
        return None, [*problems, found("case-schema-invalid", exc.message)]
    try:
        files = _file_problems(case)
        problems += [found("case-files-invalid", message) for message in files]
        if not files:
            problems += [found("case-leak", message) for message in _leaks(case)]
            problems += [found("label-invalid", message) for message in _label_problems(case)]
    except (FieldError, OSError, UnicodeDecodeError) as exc:
        problems.append(found("case-files-invalid", str(exc)))
    return case, problems


def load_corpus(
    root: Path, split: str = CALIBRATION
) -> tuple[Corpus | None, tuple[Diagnostic, ...]]:
    """Read the corpus and run the static layer; `None` means there is no readable manifest.

    `Corpus.cases` holds only the cases without a diagnostic of their own.
    """
    manifest_path = root / MANIFEST_NAME
    try:
        manifest = fields.obj(
            fields.read_json(manifest_path, MANIFEST_NAME),
            "manifest",
            frozenset({"schema", "corpus_version", "split", "cases"}),
        )
        fields.member(manifest["schema"], "manifest.schema", (MANIFEST_SCHEMA,))
        version = fields.text(manifest["corpus_version"], "manifest.corpus_version")
        if _SEMVER.fullmatch(version) is None:
            raise fields.refuse("manifest.corpus_version", "must be MAJOR.MINOR.PATCH")
        actual_split = fields.member(manifest["split"], "manifest.split", SPLITS)
        entries = fields.items(manifest["cases"], "manifest.cases")
        if not entries:
            raise fields.refuse("manifest.cases", "must not be empty")
    except FieldError as exc:
        return None, (Diagnostic("manifest-invalid", exc.message),)
    problems: list[Diagnostic] = []
    if split == CALIBRATION and (actual_split == HOLDOUT or (root / HOLDOUT).exists()):
        return None, (
            Diagnostic(
                "holdout-in-public-corpus",
                "holdout cases must stay outside the repository; pass them through --holdout-dir",
            ),
        )
    if split != actual_split:
        return None, (Diagnostic("manifest-invalid", f"the split must be {split}"),)
    cases: list[Case] = []
    seen: set[str] = set()
    for value in entries:
        try:
            case, found = _load_case(root, split, value)
        except FieldError as exc:
            problems.append(Diagnostic("manifest-invalid", exc.message))
            continue
        name = str(value["case_id"]) if isinstance(value, dict) else ""
        if name in seen:
            found.append(Diagnostic("manifest-invalid", "the case is listed twice", name))
        seen.add(name)
        problems += found
        if case is not None and not found:
            cases.append(case)
    directory = root / split
    # Git does not keep a directory without files, so such a leftover of a tool is not a case.
    present = {
        path.relative_to(directory).parts[0]
        for path in directory.rglob("*")
        if path.is_symlink() or not path.is_dir()
    }
    problems += [
        Diagnostic("case-unlisted", "is not in the manifest", name)
        for name in sorted(present - seen)
    ]
    return (
        Corpus(root, version, split, fields.sha256_file(manifest_path), tuple(cases)),
        tuple(problems),
    )
