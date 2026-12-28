"""Command line of the Review benchmark."""

from __future__ import annotations

import argparse
import secrets
import sys
from dataclasses import replace
from pathlib import Path

from harness.errors import HarnessError, print_and_exit
from harness.storage import storage_path, storage_root

from .corpus import CALIBRATION, HOLDOUT, LANGUAGES, Corpus, load_corpus
from .programs import detect_toolchains
from .record import MINIMUM_REPEATS
from .reviewer import AgentCommand, CommandConfig, CommandReviewer, load_config
from .runner import RunPlan, execute_run
from .sandbox import SandboxUnavailable, bwrap_agent, bwrap_repro_sandbox
from .validator import EXIT_ENVIRONMENT, EXIT_INVALID, SDK_MISSING, validate_corpus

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
    run = commands.add_parser("run", help="review the blind checkouts and score the findings")
    run.add_argument("--reviewer-config", type=Path, required=True, help="JSON file (README.md)")
    run.add_argument("--holdout-dir", type=Path, help="run this holdout instead of calibration")
    run.add_argument("--repeats", type=int, default=MINIMUM_REPEATS, help="3 or more")
    run.add_argument("--language", choices=LANGUAGES, help="run only this language")
    run.add_argument("--seed", type=int, help="the order of the sessions; random by default")
    return parser


def repository_roots() -> tuple[Path, ...]:
    """This checkout and the main one of a linked worktree."""
    return ROOT, storage_root(ROOT).parent


def _corpus_source(holdout_dir: Path | None, corpus_dir: Path | None = None) -> tuple[Path, str]:
    """The corpus root and its split; a holdout corpus inside the repository is refused."""
    if holdout_dir is None:
        return (corpus_dir or PUBLIC_CORPUS).resolve(), CALIBRATION
    root = holdout_dir.resolve()
    if any(root.is_relative_to(item) or item.is_relative_to(root) for item in repository_roots()):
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


def _selected_corpus(root: Path, split: str, language: str | None) -> Corpus | None:
    """The corpus of a run; the static layer must pass for the whole split first."""
    corpus, diagnostics = load_corpus(root, split)
    for diagnostic in diagnostics:
        print(diagnostic)
    if corpus is None or diagnostics:
        return None
    languages = _languages(language)
    return replace(corpus, cases=tuple(c for c in corpus.cases if c.language in languages))


def _hidden_roots(corpus: Corpus, config: CommandConfig) -> list[Path]:
    """What a reviewer must not see: every checkout, the corpus, the reports and its own list."""
    reports = storage_path(ROOT, "reports")
    hidden = [*repository_roots(), reports, corpus.root, *config.masked]
    if any(item.is_relative_to(corpus.root) for item in config.instructions):
        raise UsageError(
            "an instruction file lies in the corpus", remedy="keep the instructions elsewhere"
        )
    return hidden


def _run(args: argparse.Namespace) -> int:
    root, split = _corpus_source(args.holdout_dir)
    config = load_config(args.reviewer_config)
    corpus = _selected_corpus(root, split, args.language)
    if corpus is None:
        return EXIT_INVALID
    seed = secrets.randbelow(2**32) if args.seed is None else args.seed
    plan = RunPlan(corpus, args.repeats, seed)
    toolchains = detect_toolchains()
    if not all(toolchains.supports(case.language) for case in corpus.cases):
        print(f"{SDK_MISSING}: install the .NET SDK or pass --language python")
        return EXIT_ENVIRONMENT
    try:
        sandbox = bwrap_repro_sandbox(toolchains)
        isolation = bwrap_agent(_hidden_roots(corpus, config))
    except SandboxUnavailable as exc:
        print(f"sandbox-unavailable: {exc.message}\nREMEDY: {exc.remedy}")
        return EXIT_ENVIRONMENT
    reviewer = CommandReviewer(AgentCommand(config, isolation))
    record = execute_run(plan, config.agent, reviewer, sandbox)
    directory = storage_path(ROOT, "reports", "review-benchmark", record.run_id)
    directory.mkdir(parents=True)
    (directory / "run.json").write_text(record.text(), encoding="utf-8")
    print(directory)
    return 0


def main(argv: list[str]) -> int:
    """0 done, 1 defective corpus, 2 refused request, 3 the environment is not ready."""
    args = _parser().parse_args(argv)
    if sys.platform == "win32":
        print("platform-unsupported: the Review benchmark runs on POSIX hosts only")
        return EXIT_ENVIRONMENT
    try:
        return {"validate": _validate, "run": _run}[args.command](args)
    except HarnessError as exc:
        return print_and_exit(exc)
