#!/usr/bin/env python3
"""Plan and apply a release cut: next version from changelog fragments, section, version files.

`plan` writes nothing and prints the computed version and the fragments. `apply` refuses a
`--version` that differs from the recomputed one, then assembles the changelog section, deletes
the fragments and writes the version into every version file. Exit codes: 0 success, 1 a release
error (one line on stderr), 2 an argument error.
"""

from __future__ import annotations

import argparse
import datetime
import importlib
import importlib.machinery
import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType


def _release_module() -> ModuleType:
    """Import `harness.release` from the matching `.harness` install or the source `harness` package."""
    script_path = Path(__file__).resolve()
    for parent in script_path.parents:
        rel_parts = script_path.relative_to(parent).parts
        order = (
            (Path(".harness/release/__init__.py"), Path("harness/release/__init__.py"))
            if rel_parts and rel_parts[0] == ".harness"
            else (
                Path("harness/release/__init__.py"),
                Path(".harness/release/__init__.py"),
            )
        )
        for relative in order:
            path = parent / relative
            if not path.is_file():
                continue
            harness_root = path.parent.parent
            repo_root = harness_root.parent
            if str(repo_root) not in sys.path:
                sys.path.insert(0, str(repo_root))
            if (
                harness_root.name != "harness"
                or not (harness_root / "__init__.py").is_file()
            ):
                spec = importlib.machinery.ModuleSpec("harness", None, is_package=True)
                spec.submodule_search_locations = [str(harness_root)]
                sys.modules["harness"] = importlib.util.module_from_spec(spec)
            return importlib.import_module("harness.release")
    raise RuntimeError("harness release module is missing; run harness update")


def _config(release: ModuleType, repo: Path) -> object:
    return release.load_release_config(repo)


def _plan(release: ModuleType, repo: Path) -> tuple[dict[str, object], object]:
    """Return the printable plan and the parsed release config."""
    config = _config(release, repo)
    resolution = release.resolve_version_files(repo, config)
    found = release.read_fragments(repo / config.fragments_dir)
    if not found:
        raise release.NoFragmentsError(
            f"{config.fragments_dir}: no changelog fragments; nothing to release"
        )
    plan = {
        "current": resolution.version,
        "version": release.next_version(
            resolution.version, (fragment.bump for _, fragment in found)
        ),
        "version_files": list(resolution.files),
        "changelog": config.changelog,
        "fragments": [
            {
                "path": f"{config.fragments_dir}/{path.name}",
                "issue": fragment.issue,
                "bump": fragment.bump,
                "category": fragment.category,
                "text": fragment.text,
            }
            for path, fragment in found
        ],
    }
    return plan, config


def _apply(
    release: ModuleType, repo: Path, version: str, date: datetime.date
) -> dict[str, object]:
    plan, config = _plan(release, repo)
    if plan["version"] != version:
        raise release.ReleaseError(
            f"computed version {plan['version']} differs from --version {version}; "
            "the fragments changed after the plan was confirmed"
        )
    assembled = release.assemble_release(repo, config, date)
    files = list(plan["version_files"])
    for name in files:
        release.provider_for(repo / name).write(repo / name, assembled.version)
    synced_locks: list[str] = []
    for name in files:
        target = repo / name
        if target.name != "pyproject.toml":
            continue
        lock_path = release.sync_uv_lock_version(target, assembled.version)
        if lock_path is not None:
            relative = lock_path.relative_to(repo).as_posix()
            if relative not in synced_locks:
                synced_locks.append(relative)
    return {
        "version": assembled.version,
        "changed": [plan["changelog"], *files, *synced_locks],
        "removed": list(assembled.removed),
    }


def _date(value: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid date {value!r}; expected YYYY-MM-DD"
        ) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    plan_parser = commands.add_parser(
        "plan", help="print the computed version and fragments"
    )
    plan_parser.add_argument("--repo", type=Path, required=True)
    apply_parser = commands.add_parser(
        "apply", help="assemble the section and bump version files"
    )
    apply_parser.add_argument("--repo", type=Path, required=True)
    apply_parser.add_argument("--version", required=True)
    apply_parser.add_argument("--date", type=_date, default=None)
    args = parser.parse_args(argv)

    release = _release_module()
    repo = args.repo.resolve()
    try:
        if args.command == "plan":
            result, _ = _plan(release, repo)
        else:
            result = _apply(
                release, repo, args.version, args.date or datetime.date.today()
            )
    except ValueError as exc:
        print(f"release_cut: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
