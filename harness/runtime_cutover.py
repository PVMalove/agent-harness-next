# Copyright (c) 2026 Malov Pavel (p.malove@yandex.ru)
# SPDX-License-Identifier: BUSL-1.1
# Licensed under the Business Source License 1.1 (BSL-1.1).
# Commercial use, sale, or use in commercial application development is strictly
# prohibited without prior written permission from the copyright holder.
# Removing or altering this header is prohibited and voids all license rights.

"""Переход state проекта на runtime store при `harness update` до 2.0.0 (ADR 0020, раздел 6; #814).

Coordinator 2.0.0 не работает на файловом ledger. Поэтому `harness update` на state с `ledger.json`
версии 3 до установки файлов проверяет предусловия `harness-runtime migrate --check`, а после
установки запускает `harness-runtime migrate` с human approval из своих флагов. Проект без state и
проект, уже переведённый на store, обновляются как раньше: store нового проекта создаёт первый
`harness-runtime serve`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from harness.errors import HarnessError
from harness.fmea.ids import FmeaId
from harness.storage import ORCHESTRATION_STATE_REL

STATE_REL = ORCHESTRATION_STATE_REL

#: The release build in a harness checkout, as `runtime-autostart` looks for it first.
CHECKOUT_BINARY = Path("native/harness-runtime/target/release/harness-runtime")
APPROVAL_FLAGS = ("approved_by", "approved_at", "reason")
#: The pointer version of the runtime-store epoch.
STORE_VERSION = 4
#: Upper bound for one `harness-runtime migrate` invocation.
CUTOVER_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True)
class CutoverApproval:
    """Human approval metadata for cutting over a version-3 ledger to the runtime store."""

    approved_by: str | None = None
    approved_at: str | None = None
    reason: str | None = None

    def as_tuple(self) -> tuple[str | None, str | None, str | None]:
        return (self.approved_by, self.approved_at, self.reason)


@dataclass(frozen=True)
class Cutover:
    """The migrate that `harness update` runs after it installed the files."""

    binary: Path
    approval: tuple[str, str, str]


def _ledger_version(repo: Path) -> int | None:
    pointer = repo / STATE_REL / "ledger.json"
    if not pointer.is_file():
        return None
    try:
        version = json.loads(pointer.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError) as exc:
        raise HarnessError(
            f"{pointer} is not a readable ledger pointer",
            remedy=f"restore {pointer} from the backup of the state directory, then repeat",
        ) from exc
    return version if isinstance(version, int) else None


def _checkout_binary_candidates(
    root: Path, *, is_windows: bool | None = None
) -> tuple[Path, ...]:
    windows = (
        (os.name == "nt" or sys.platform == "win32")
        if is_windows is None
        else is_windows
    )
    base = root / CHECKOUT_BINARY
    if windows and base.suffix.lower() != ".exe":
        return (base.with_suffix(".exe"), base)
    return (base,)


def _binary(repo: Path, *, is_windows: bool | None = None) -> Path | None:
    """`harness-runtime`: the release build of the checkout, then the one on PATH."""
    windows = (
        (os.name == "nt" or sys.platform == "win32")
        if is_windows is None
        else is_windows
    )
    for root in (repo, Path(__file__).resolve().parents[1]):
        for built in _checkout_binary_candidates(root, is_windows=windows):
            if built.is_file():
                return built
    names = (
        ("harness-runtime.exe", "harness-runtime") if windows else ("harness-runtime",)
    )
    for name in names:
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _command(repo: Path, approval: tuple[str, str, str] | None = None) -> str:
    by, at, reason = approval or ("<human>", "<RFC 3339 time>", "<reason>")
    return (
        f"harness update {repo} --approved-by {by} --approved-at {at} --reason {reason!r}"
        if approval is None
        else f"harness-runtime migrate --repo {repo} --approved-by {by} --approved-at {at} "
        f"--reason {reason!r}"
    )


def _refusal(result: subprocess.CompletedProcess[str], step: str) -> HarnessError:
    lines = result.stderr.strip().splitlines()
    remedy = next(
        (line.removeprefix("REMEDY: ") for line in lines if line.startswith("REMEDY:")),
        "",
    )
    message = next(
        (line.removeprefix("ERROR: ") for line in lines if line.startswith("ERROR:")),
        "",
    )
    return HarnessError(
        f"{step} refused (exit {result.returncode}): {message or result.stderr.strip()}",
        remedy=remedy or "read the output of harness-runtime above",
    )


def _run_runtime(
    argv: list[str], *, step: str, timeout_seconds: float
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as exc:
        raise HarnessError(
            f"{step} timed out after {timeout_seconds:g}s",
            remedy="check whether another process holds the runtime store and retry",
        ) from exc


def prepare(
    repo: Path,
    approval: CutoverApproval | None = None,
    *,
    timeout_seconds: float = CUTOVER_TIMEOUT_SECONDS,
) -> Cutover | None:
    """Before any file is installed: the migrate this update owes, or `None`.

    Raises `HarnessError` (the update installs nothing) when the approval is partial or missing
    for a version-3 ledger, the ledger is older than version 3, the runtime is not found or
    `harness-runtime migrate --check` refuses."""
    supplied = approval.as_tuple() if approval is not None else (None, None, None)
    if any(supplied) and not all(supplied):
        raise HarnessError(
            "--approved-by, --approved-at and --reason come together",
            fmea=FmeaId.RUNTIME_CUTOVER_APPROVAL_PARTIAL,
        )
    version = _ledger_version(repo)
    if version is None or version == STORE_VERSION:
        return None
    if version in (1, 2):
        raise HarnessError(
            f"the ledger of {repo} is version {version}; harness 2.0.0 cuts over only version 3",
            remedy="run 'coordinator.py ledger migrate' of the last 1.x release first, then "
            f"repeat {_command(repo)}",
        )
    if not all(supplied):
        raise HarnessError(
            "harness 2.0.0 runs only on the runtime store, and the ledger of this project is "
            "version 3: the update cuts it over, which needs the approval of a human",
            remedy=f"repeat {_command(repo)}",
        )
    binary = _binary(repo)
    if binary is None:
        raise HarnessError(
            "harness-runtime is not found: neither a release build in the checkout nor on PATH",
            fmea=FmeaId.RUNTIME_BINARY_MISSING,
        )
    checked = _run_runtime(
        [str(binary), "migrate", "--check", "--repo", str(repo)],
        step="harness-runtime migrate --check",
        timeout_seconds=timeout_seconds,
    )
    if checked.returncode != 0:
        raise _refusal(checked, "harness-runtime migrate --check")
    by, at, reason = (str(value) for value in supplied)
    return Cutover(binary=binary, approval=(by, at, reason))


def run(
    repo: Path,
    cutover: Cutover,
    *,
    timeout_seconds: float = CUTOVER_TIMEOUT_SECONDS,
) -> str:
    """After the files are installed: `harness-runtime migrate` with the approval of the update.

    Returns the trimmed stdout emitted by `harness-runtime migrate`.
    A refusal or an interrupted migrate leaves the file ledger the authority; coordinator 2.0.0
    then refuses until a repeated migrate or the return to 1.x (ADR 0020, section 6)."""
    by, at, reason = cutover.approval
    migrated = _run_runtime(
        [
            str(cutover.binary),
            "migrate",
            "--repo",
            str(repo),
            "--approved-by",
            by,
            "--approved-at",
            at,
            "--reason",
            reason,
        ],
        step="harness-runtime migrate",
        timeout_seconds=timeout_seconds,
    )
    if migrated.returncode != 0:
        error = _refusal(migrated, "harness-runtime migrate")
        raise HarnessError(
            f"the files are installed, but {error.message}",
            remedy=f"{error.remedy}; repeat {_command(repo, cutover.approval)} or return the "
            "project to the last 1.x release",
        )
    return migrated.stdout.strip()
