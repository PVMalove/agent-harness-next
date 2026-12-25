"""Shared freshness check for the `native/harness-runtime` release binary (#1524).

Used by both `harness health` (`orchestration.runtime_build`) and the Claude Code hook helper
`runtime_autostart.py` so their verdicts never diverge. Stdlib-only, Python 3.9+.
"""

from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path, PurePosixPath
from typing import Iterator, List, Optional

WORKSPACE = PurePosixPath("native/harness-runtime")
BINARY = "harness-runtime"
# Build from the workspace directory so rustup selects the pinned `rust-toolchain.toml` (#1441).
BUILD = "cd native/harness-runtime && cargo build --release"


def binary_filename(platform: Optional[str] = None) -> str:
    """Release binary filename for the given platform (`sys.platform` by default)."""
    target = sys.platform if platform is None else platform
    return f"{BINARY}.exe" if target == "win32" else BINARY


def dep_info_paths(text: str) -> Iterator[str]:
    """Dependency paths from cargo dep-info: after `<target>: `, spaces inside paths are escaped."""
    joined = text.replace("\\\r\n", " ").replace("\\\n", " ")
    for line in joined.splitlines():
        head, sep, rest = line.partition(": ")
        if not sep or not head:
            continue
        for token in re.split(r"(?<!\\) +", rest.strip()):
            if token:
                yield token.replace("\\ ", " ")
        return


def stale(workspace: Path, binary_path: Path) -> bool:
    """Whether a release build is stale: any dep-info file, `Cargo.lock`, or `Cargo.toml` is
    newer than `binary_path`, or dep-info is missing, unreadable, or empty."""
    try:
        built = binary_path.stat().st_mtime
        text = (binary_path.parent / f"{BINARY}.d").read_text("utf-8")
    except (OSError, ValueError):
        return True
    sources = list(dep_info_paths(text))
    if not sources:
        return True
    sources.append(str(workspace / "Cargo.lock"))
    sources.append(str(workspace / "Cargo.toml"))
    sources.extend(str(path) for path in sorted(workspace.glob("crates/*/Cargo.toml")))
    for source in sources:
        try:
            if Path(source).stat().st_mtime > built:
                return True
        except OSError:
            return True
    return False


def binary(main: Path, *, platform: Optional[str] = None) -> List[str]:
    """Resolve the runtime binary kind and path for `main`.

    Returns `[kind, path]` where `kind` is:
    - `source` / `stale` / `unbuilt` when `main / native/harness-runtime/Cargo.toml` exists;
    - `path` / `missing` otherwise (installed `harness-runtime` on `PATH` or absent).
    """
    workspace = main / WORKSPACE
    if (workspace / "Cargo.toml").is_file():
        built = workspace / "target" / "release" / binary_filename(platform)
        if not built.is_file():
            return ["unbuilt", str(built)]
        return ["stale" if stale(workspace, built) else "source", str(built)]
    found = shutil.which(BINARY)
    return ["path", found] if found else ["missing", ""]
