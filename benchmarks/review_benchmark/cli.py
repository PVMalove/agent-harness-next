"""Command line of the Review benchmark."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from harness.errors import HarnessError, print_and_exit

from .corpus import CALIBRATION, HOLDOUT, LANGUAGES
from .programs import detect_toolchains
from .validator import EXIT_ENVIRONMENT, validate_corpus

ROOT = Path(__file__).resolve().parents[2]
PUBLIC_CORPUS = ROOT / "benchmarks" / "review-corpus"


class UsageError(HarnessError):
    """The command line asks for something the protocol forbids."""


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m benchmarks.review_benchmark")
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="check the corpus and run its oracles")
    source = validate.add_mutually_exclusive_group()
    source.add_argument("--corpus-dir", type=Path, help="another calibration corpus")
    source.add_argument("--holdout-dir", type=Path, help="a holdout corpus outside the repository")
    validate.add_argument("--language", choices=LANGUAGES, help="check only this language")
    return parser


def _corpus_source(holdout_dir: Path | None, corpus_dir: Path | None = None) -> tuple[Path, str]:
    """The corpus root and its split; a holdout corpus inside the repository is refused."""
    if holdout_dir is None:
        return (corpus_dir or PUBLIC_CORPUS).resolve(), CALIBRATION
    root = holdout_dir.resolve()
    if root.is_relative_to(ROOT) or ROOT.is_relative_to(root):
        raise UsageError(
            "--holdout-dir must be outside the repository",
            remedy="keep the holdout corpus in a private directory of its own",
        )
    return root, HOLDOUT


def _languages(selected: str | None) -> tuple[str, ...]:
    return LANGUAGES if selected is None else (selected,)


def _validate(args: argparse.Namespace) -> int:
    root, split = _corpus_source(args.holdout_dir, args.corpus_dir)
    report = validate_corpus(
        root, detect_toolchains(), languages=_languages(args.language), split=split
    )
    for case_id, status in sorted(report.statuses.items()):
        print(f"{case_id}: {status}")
    for diagnostic in report.diagnostics:
        print(diagnostic)
    if report.partial:
        print(f"partial check: only the {args.language} pairs were run")
    print({0: "corpus is valid", 1: "corpus is defective"}.get(
        report.exit_code, "corpus is not verified: the environment is not ready"
    ))
    return report.exit_code


def main(argv: list[str]) -> int:
    """0 done, 1 defective corpus, 2 refused request, 3 the environment is not ready."""
    args = _parser().parse_args(argv)
    if sys.platform == "win32":
        print("platform-unsupported: the Review benchmark runs on POSIX hosts only")
        return EXIT_ENVIRONMENT
    try:
        return _validate(args)
    except HarnessError as exc:
        return print_and_exit(exc)
