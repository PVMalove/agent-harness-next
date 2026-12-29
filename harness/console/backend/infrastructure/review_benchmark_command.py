"""The human decision on one Review benchmark finding as a command the console server runs as a
job: `python -B review_benchmark_command.py --repo <repo> --run=<id> --finding=<id> ...`. The last
stdout line is the JSON outcome of `review_benchmark.adjudicate`; the exit code is 0 for a stored
decision, 3 for a refusal without a write and 1 for a failed write."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

EXIT_CODES = {"changed": 0, "refused": 3, "write_error": 1}


def main(argv: list[str]) -> int:
    from harness.console.backend.infrastructure.review_benchmark import adjudicate

    parser = argparse.ArgumentParser(prog="review_benchmark_command", allow_abbrev=False)
    parser.add_argument("--repo", type=Path, required=True)
    for name in ("run", "finding", "verdict", "by", "rationale", "expected"):
        parser.add_argument(f"--{name}", required=True)
    args = parser.parse_args(argv)
    outcome = adjudicate(
        args.repo.expanduser().resolve(),
        run=args.run,
        finding=args.finding,
        verdict=args.verdict,
        by=args.by,
        rationale=args.rationale,
        expected=args.expected,
        now=datetime.now(UTC),
    )
    print(json.dumps(outcome))
    return EXIT_CODES[outcome["result"]]


if __name__ == "__main__":
    # The job runs in the served project: `harness` and `benchmarks` come from this harness, and
    # the modules beside this script must not shadow top-level names.
    sys.path[0] = str(Path(__file__).resolve().parents[4])
    raise SystemExit(main(sys.argv[1:]))
