#!/usr/bin/env python3
# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""Installs a minimal instruction profile plus start-project. It never installs MCP,
models, plugins, credentials, or permissions."""

from __future__ import annotations

import argparse
import os
import shlex
import shutil
import sys
from datetime import datetime
from pathlib import Path

MIN_PYTHON = (
    3,
    12,
)  # same floor as pyproject.toml, harness/bin/harness.py, scripts/test_clean_room
if sys.version_info < MIN_PYTHON:
    sys.stderr.write(
        "[ERROR] install-global.py requires Python %s+ (found %s).\n"
        % (".".join(map(str, MIN_PYTHON)), sys.version.split()[0])
    )
    sys.exit(1)

C_BLUE = "\033[1;34m"
C_GREEN = "\033[1;32m"
C_YELLOW = "\033[1;33m"
C_RED = "\033[1;31m"
C_CYAN = "\033[1;36m"
C_RESET = "\033[0m"

ENTRY_SKILLS = ["start-project", "integrate-project"]
RETIRED_ENTRY_SKILLS = ["project-harness-bootstrap", "skill-library"]
BACKUP_ROOT = None


def backup_target(target: Path, target_home: Path):
    global BACKUP_ROOT
    if not BACKUP_ROOT:
        timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        BACKUP_ROOT = target_home / ".agent-harness-backups" / timestamp

    relative = target.relative_to(target_home)
    backup_dest = BACKUP_ROOT / relative
    backup_dest.parent.mkdir(parents=True, exist_ok=True)

    shutil.move(str(target), str(backup_dest))
    print(f"  {C_YELLOW}[BACKUP]{C_RESET} Moved existing to {backup_dest}")


def install_content(
    content: bytes,
    target: Path,
    check: bool,
    replace: bool,
    target_home: Path,
    what: str,
) -> bool:
    """Place `content` at `target` under the installer's conflict policy; True when current."""
    if target.exists() or target.is_symlink():
        if (
            target.is_file()
            and not target.is_symlink()
            and target.read_bytes() == content
        ):
            print(f"  {C_GREEN}[OK]{C_RESET} {what} already matches: {target}")
            return True
        if check or not replace:
            print(
                f"  {C_RED}[CONFLICT]{C_RESET} File differs: {target} "
                "(re-run with --replace-conflicts to back it up and replace it)",
                file=sys.stderr,
            )
            return False
        backup_target(target, target_home)
    elif check:
        print(f"  {C_RED}[MISSING]{C_RESET} {target}", file=sys.stderr)
        return False

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(content)
    print(f"  {C_GREEN}[WRITE]{C_RESET} Wrote {what.lower()} to: {target}")
    return True


def install_file(
    source: Path, target: Path, check: bool, replace: bool, target_home: Path
) -> bool:
    return install_content(
        source.read_bytes(), target, check, replace, target_home, "Profile"
    )


def install_link(
    source: Path, target: Path, check: bool, replace: bool, target_home: Path
) -> bool:
    if target.is_symlink():
        try:
            if target.resolve() == source.resolve():
                print(f"  {C_GREEN}[OK]{C_RESET} Skill linked correctly: {target}")
                return True
        except OSError:
            pass  # Broken link, fall through and treat as a conflict/replace below.

    if target.exists() or target.is_symlink():
        if check or not replace:
            print(
                f"  {C_RED}[CONFLICT]{C_RESET} Target exists but is not correct link: {target} "
                "(re-run with --replace-conflicts to back it up and replace it)",
                file=sys.stderr,
            )
            return False
        backup_target(target, target_home)
    elif check:
        print(f"  {C_RED}[MISSING]{C_RESET} Link {target}", file=sys.stderr)
        return False

    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.symlink_to(source, target_is_directory=source.is_dir())
        print(f"  {C_GREEN}[LINK]{C_RESET} Created link: {target} -> {source}")
        return True
    except OSError as e:
        hint = (
            "\n      On Windows this needs either Developer Mode enabled, or this terminal\n"
            "      launched as Administrator (right-click Terminal/PowerShell/cmd -> "
            '"Run as administrator") - then re-run this command.'
            if sys.platform == "win32"
            else ""
        )
        print(
            f"  {C_RED}[ERROR]{C_RESET} Failed to create symlink: {e}{hint}",
            file=sys.stderr,
        )
        return False


def launcher_name(platform: str) -> str:
    """File name of the `harness` launcher on `platform`."""
    return "harness.cmd" if platform == "win32" else "harness"


def launcher_text(harness_py: Path, platform: str) -> bytes:
    """Launcher that runs `harness_py` with the user's Python on `platform`."""
    if platform == "win32":
        return f'@echo off\r\npython -B "{harness_py}" %*\r\n'.encode("utf-8")
    return (f'#!/bin/sh\nexec python3 -B {shlex.quote(str(harness_py))} "$@"\n').encode(
        "utf-8"
    )


def install_launcher(
    kit_root: Path,
    check: bool,
    replace: bool,
    target_home: Path,
    platform: str = sys.platform,
) -> bool:
    """Install `~/.local/bin/harness` (`harness.cmd` on Windows) for this checkout's CLI."""
    target = target_home / ".local" / "bin" / launcher_name(platform)
    content = launcher_text(kit_root / "harness" / "bin" / "harness.py", platform)
    if not install_content(content, target, check, replace, target_home, "Launcher"):
        return False
    if not check:
        target.chmod(0o755)
    path_dirs = [
        Path(entry) for entry in os.environ.get("PATH", "").split(os.pathsep) if entry
    ]
    if target.parent not in path_dirs:
        print(
            f"  {C_YELLOW}[INFO]{C_RESET} {target.parent} is not on PATH; add it to run `harness`"
        )
    return True


def install_entries(
    destination: Path, kit_root: Path, check: bool, replace: bool, target_home: Path
) -> bool:
    for name in ENTRY_SKILLS:
        source = kit_root / "global-skills" / name
        if not (source / "SKILL.md").is_file():
            print(
                f"  {C_RED}[ERROR]{C_RESET} Missing entry skill source: {source}",
                file=sys.stderr,
            )
            return False
        if not install_link(source, destination / name, check, replace, target_home):
            return False
    return True


def retire_entries(destination: Path, kit_root: Path, check: bool) -> bool:
    for name in RETIRED_ENTRY_SKILLS:
        target = destination / name
        if not target.exists() and not target.is_symlink():
            continue

        expected = kit_root / "global-skills" / name
        if not target.is_symlink():
            print(
                f"  {C_RED}[CONFLICT]{C_RESET} Retired managed entry is not a symlink: {target}",
                file=sys.stderr,
            )
            return False

        try:
            current = target.resolve()
            if current != expected.resolve():
                print(
                    f"  {C_RED}[CONFLICT]{C_RESET} Retired entry has a foreign target: {target} -> {current}",
                    file=sys.stderr,
                )
                return False
        except OSError:
            pass  # Broken link - still safe to remove below.

        if check:
            print(
                f"  {C_RED}[ERROR]{C_RESET} Retired entry still installed: {target}",
                file=sys.stderr,
            )
            return False

        target.unlink()
        print(f"  {C_YELLOW}[RETIRE]{C_RESET} Removed legacy skill: {target}")
    return True


def main():
    parser = argparse.ArgumentParser(
        description="Installs a minimal instruction profile plus start-project. "
        "It never installs MCP, models, plugins, credentials, or permissions."
    )
    parser.add_argument(
        "--target-home", required=True, type=Path, help="Target home directory"
    )
    parser.add_argument(
        "--runtime",
        action="append",
        default=[],
        choices=[
            "codex",
            "claude",
            "gemini",
            "antigravity",
            "kimi",
            "opencode",
            "hermes",
        ],
        help="Target runtime(s)",
    )
    parser.add_argument(
        "--cli",
        action="store_true",
        help="Install the `harness` launcher into ~/.local/bin for this checkout's CLI",
    )
    parser.add_argument(
        "--check", action="store_true", help="Dry run, only check status"
    )
    parser.add_argument(
        "--replace-conflicts",
        action="store_true",
        help="Replace conflicting files and back them up",
    )
    parser.add_argument(
        "--skills-only", action="store_true", help="Only install skills, not profiles"
    )

    args = parser.parse_args()
    if not args.runtime and not args.cli:
        parser.error("pass at least one --runtime, or --cli")

    target_home = args.target_home.resolve()
    if not target_home.is_dir():
        print(
            f"{C_RED}[ERROR] Target home must already exist: {target_home}{C_RESET}",
            file=sys.stderr,
        )
        sys.exit(1)

    # Script lives in bin/, one level below the kit root.
    script_dir = Path(__file__).resolve().parent
    kit_root = script_dir.parent
    profile_path = kit_root / "global" / "AGENTS.md"

    print(f"{C_BLUE}======================================================{C_RESET}")
    print(f"{C_CYAN} Starting Agent Global Setup{C_RESET}")
    print(f"{C_BLUE}======================================================{C_RESET}")
    print(f"Target Home Directory: {C_GREEN}{target_home}{C_RESET}")
    print(f"Source Kit Root:       {C_GREEN}{kit_root}{C_RESET}")
    if args.check:
        print(f"{C_YELLOW}Mode: CHECK (Dry Run){C_RESET}")

    status = 0

    configs = {
        "codex": (".codex/AGENTS.md", ".agents/skills"),
        "claude": (".claude/CLAUDE.md", ".claude/skills"),
        "gemini": (".gemini/GEMINI.md", ".agents/skills"),
        "antigravity": (".gemini/config/AGENTS.md", ".gemini/config/skills"),
        "kimi": (".kimi-code/AGENTS.md", ".agents/skills"),
        "opencode": (".config/opencode/AGENTS.md", ".agents/skills"),
        "hermes": (None, ".hermes/skills"),  # Hermes reads the project's own AGENTS.md.
    }

    for runtime in args.runtime:
        print(f"\n{C_CYAN}>>> Configuring Runtime: {C_GREEN}{runtime}{C_RESET}")

        profile_dest_rel, skills_dest_rel = configs[runtime]
        skills_dest = target_home / skills_dest_rel

        if profile_dest_rel and not args.skills_only:
            profile_dest = target_home / profile_dest_rel
            if not install_file(
                profile_path,
                profile_dest,
                args.check,
                args.replace_conflicts,
                target_home,
            ):
                status = 1
        elif runtime == "hermes":
            print(
                f"  {C_BLUE}[INFO]{C_RESET} Skipping profile for Hermes (reads project AGENTS.md)"
            )

        if not retire_entries(skills_dest, kit_root, args.check):
            status = 1
        if not install_entries(
            skills_dest, kit_root, args.check, args.replace_conflicts, target_home
        ):
            status = 1

    if args.cli:
        print(f"\n{C_CYAN}>>> Installing the harness launcher{C_RESET}")
        if not install_launcher(
            kit_root, args.check, args.replace_conflicts, target_home
        ):
            status = 1

    print(f"\n{C_BLUE}======================================================{C_RESET}")
    if status == 0:
        print(f"{C_GREEN}[OK] Installation completed successfully!{C_RESET}")
    else:
        print(
            f"{C_RED}[FAIL] Installation finished with errors (see conflicts above).{C_RESET}"
        )
    if BACKUP_ROOT:
        print(f"Files backed up to: {C_YELLOW}{BACKUP_ROOT}{C_RESET}")
    print(f"{C_BLUE}======================================================{C_RESET}")

    sys.exit(status)


if __name__ == "__main__":
    main()
