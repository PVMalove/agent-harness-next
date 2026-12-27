"""Проверка PR тикета: нужен фрагмент changelog, а changelog и значение версии не меняются.

Функция чистая: вызывающий передаёт строки `git diff --name-status --no-renames <base>...<head>`
и тексты файлов версии и фрагментов на base и head.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from pathlib import PurePosixPath

from .config import ReleaseConfig
from .fragments import README, FragmentError, parse_fragment
from .versions import ReleaseError, provider_for


@dataclass(frozen=True)
class ChangedFile:
    """One `--name-status` entry (`A`, `M`, `D`) with the file text at base and head when needed."""

    path: str
    status: str
    before: str | None = None
    after: str | None = None


def _version_reason(change: ChangedFile) -> str | None:
    if change.status != "M" or change.before is None or change.after is None:
        return f"{change.path}: only a release cut adds, deletes or changes the version"
    provider = provider_for(change.path)
    try:
        before = provider.read_text(change.before)
        after = provider.read_text(change.after)
    except ReleaseError as exc:
        return f"{change.path}: cannot read the version ({exc})"
    if before != after:
        return f"{change.path}: only a release cut changes the version ({before} -> {after})"
    return None


def _is_fragment(path: str, fragments_dir: str) -> bool:
    pure = PurePosixPath(path)
    return (
        str(pure.parent) == fragments_dir
        and pure.suffix == ".md"
        and pure.name != README
    )


def check_pull_request(
    diff: Iterable[ChangedFile],
    is_release_cut: bool,
    *,
    version_files: Collection[str],
    config: ReleaseConfig = ReleaseConfig(),
) -> tuple[str, ...]:
    """Return the rejection reasons of a ticket PR diff; an empty tuple accepts it."""
    if is_release_cut:
        return ()
    reasons: list[str] = []
    has_fragment = False
    for change in diff:
        if change.path == config.changelog:
            reasons.append(
                f"{change.path}: only a release cut edits the changelog; add a fragment instead"
            )
        elif change.path in version_files:
            reason = _version_reason(change)
            if reason:
                reasons.append(reason)
        elif change.status in ("A", "M") and _is_fragment(
            change.path, config.fragments_dir
        ):
            has_fragment = True
            if change.after is None:
                reasons.append(f"{change.path}: fragment text is missing")
                continue
            try:
                parse_fragment(change.after, change.path)
            except FragmentError as exc:
                reasons.append(str(exc))
    if not has_fragment:
        reasons.append(
            f"{config.fragments_dir}: no changelog fragment <issue>.md in the pull request"
        )
    return tuple(reasons)
